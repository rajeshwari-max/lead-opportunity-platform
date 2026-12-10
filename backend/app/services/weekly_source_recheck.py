"""Weekly check of every source that is not giving leads.

A source can stop giving leads in two ways, and each needs a different check:

1. It is OUT of the nightly scrape: switched off in source_manifest.py
   (production_enabled=False, e.g. a page of past grants, invitation-only,
   or a site that blocked us), or paused/dropped in Directories. Nothing
   looked at these again, so if one of them later published an open call the
   platform never knew. Once a week each one is now read again in CHECK-ONLY
   mode: up to LOP_SOURCE_RECHECK_PAGES pages, LOP_SOURCE_RECHECK_SOURCE_TIMEOUT_S
   per source, one source at a time. NOTHING IS SAVED: no lead is stored, no
   status is changed. The rows are only counted, run through the same
   opportunity filter the nightly scrape uses, and their closing dates read.
   A source showing calls that pass the filter and close in the future is
   reported as "has open calls again" for a person to switch back on.
   A site that blocked us is simply read the normal way once more; if it still
   shows a bot check it is reported as still blocked. No check is bypassed.

2. It is IN the nightly scrape but has stored no new lead for
   LOP_SOURCE_RECHECK_QUIET_DAYS (default 7). These are already read every
   night, so reading them again would add nothing; the weekly email lists them
   with their latest result, when they last gave a new lead and their live
   leads, so none of them goes unnoticed.

The email goes to the alert address (same as the nightly report). Scheduled
weekly (default Sunday 19:30 IST) so it ends before the 22:00 scrape; it is
skipped if a scrape is running. `scripts/recheck_sources.py` runs it on demand.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from html import escape

from sqlalchemy import func, select

from app.core.config import BASE_DIR, settings

log = logging.getLogger("scraper")

LAST_REPORT = BASE_DIR / "data" / "source_recheck_last.json"

OPEN = "open_again"          # calls that pass the filter and close in the future
NOT_OPEN = "listings_not_open"
EMPTY = "nothing_found"
UNREADABLE = "could_not_read"
TIMED_OUT = "timed_out"

VERDICT_WORDS = {
    OPEN: "Has open calls again: consider switching it back on",
    NOT_OPEN: "Listings found, but none open (no future closing date)",
    EMPTY: "Page read, nothing listed",
    UNREADABLE: "Could not read the site",
    TIMED_OUT: "Ran out of time before finishing",
}
_ORDER = (OPEN, NOT_OPEN, EMPTY, UNREADABLE, TIMED_OUT)


# ------------------------------------------------------------ which sources

def sources_to_check(db, quiet_days: int | None = None) -> dict:
    """{'off': [{key, source, why}], 'quiet': [{key, source, ...}]}."""
    import app.scrapers  # noqa: F401
    from app.database.models import DirectoryEntry, Opportunity, ScrapeRun
    from app.scrapers.registry import SCRAPER_REGISTRY
    from app.services.actionable import strict_actionable_clause
    from app.services.source_manifest import disabled_sources

    quiet_days = settings.source_recheck_quiet_days if quiet_days is None else quiet_days
    names = {k: (getattr(c, "display_name", "") or k) for k, c in SCRAPER_REGISTRY.items()}
    held = disabled_sources(names)
    directory: dict[str, str] = {}
    for scope, status in db.execute(
            select(DirectoryEntry.scope, DirectoryEntry.status)
            .where(DirectoryEntry.kind == "website", DirectoryEntry.scope != "")).all():
        if status in ("paused", "dropped") or scope not in directory:
            directory[scope] = status

    off = []
    for key, name in names.items():
        if key in held:
            off.append({"key": key, "source": name,
                        "why": "switched off in the code: "
                               + " ".join(held[key].split())[:160]})
        elif directory.get(key) in ("paused", "dropped"):
            off.append({"key": key, "source": name,
                        "why": f"{directory[key]} in Directories"})
    off_keys = {o["key"] for o in off}

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    since = now - timedelta(days=quiet_days)
    gave_recently = {k for (k,) in db.execute(
        select(ScrapeRun.source_key).where(
            ScrapeRun.started_at >= since, ScrapeRun.saved > 0).distinct()).all()}
    last_new = dict(db.execute(
        select(ScrapeRun.source_key, func.max(ScrapeRun.started_at))
        .where(ScrapeRun.saved > 0).group_by(ScrapeRun.source_key)).all())
    latest: dict = {}
    for run in db.scalars(select(ScrapeRun).where(
            ScrapeRun.started_at >= since, ScrapeRun.status != "running")
            .order_by(ScrapeRun.started_at.desc())):
        latest.setdefault(run.source_key, run)
    live = dict(db.execute(
        select(Opportunity.source_website, func.count())
        .where(strict_actionable_clause()).group_by(Opportunity.source_website)).all())

    quiet = []
    for key, name in names.items():
        if key in off_keys or key in gave_recently:
            continue
        run = latest.get(key)
        if run is None:
            last = "no run in the last %d days" % quiet_days
        else:
            outcome = (run.outcome or run.status or "").replace("_", " ")
            last = f"{outcome}: found {int(run.found or 0)}, new {int(run.saved or 0)}"
            msg = " ".join((run.error_message or "").split())
            if msg and run.status == "failed":
                last += f". {msg[:160]}"
        ln = last_new.get(key)
        quiet.append({
            "key": key, "source": name, "last_result": last,
            "last_new_lead": ln.strftime("%d %b %Y") if ln else "never",
            "days_since_new": (now - ln).days if ln else None,
            "review": directory.get(key) == "review",
            "live": int(live.get(name, 0)),
        })
    quiet.sort(key=lambda q: (-(q["days_since_new"] or 10_000), q["source"].lower()))
    off.sort(key=lambda o: o["source"].lower())
    return {"off": off, "quiet": quiet, "quiet_days": quiet_days}


# ------------------------------------------------------------ check-only read

async def _read(scraper, pages: int, timeout_s: float) -> tuple[list, int, str]:
    """Walk up to `pages` pages; return (rows, pages_read, error). Saves nothing."""
    stop, pause = asyncio.Event(), asyncio.Event()
    pause.set()
    rows: list = []
    count = 0

    async def progress(event, payload):
        return None

    async def walk():
        nonlocal count
        iterator = scraper.crawl(stop, pause, progress)
        try:
            async for batch in iterator:
                count += 1
                rows.extend(batch)
                if count >= pages:
                    stop.set()
                    break
        finally:
            closer = getattr(iterator, "aclose", None)
            if closer is not None:
                await closer()

    try:
        await asyncio.wait_for(walk(), timeout=timeout_s)
        return rows, count, ""
    except asyncio.TimeoutError:
        stop.set()
        return rows, count, "timeout"
    except Exception as exc:                                    # noqa: BLE001
        stop.set()
        return rows, count, f"{type(exc).__name__}: {' '.join(str(exc).split())[:160]}"


def judge(scraper, rows: list, pages: int, error: str, today=None) -> dict:
    """Turn one check-only read into a verdict and up to three examples."""
    from app.services.actionable import application_today
    from app.services.deadline_parser import DeadlineParser
    from app.services.opportunity_gate import is_opportunity

    today = today or application_today()
    parser = DeadlineParser()
    curated = bool(getattr(scraper, "curated", False))
    passed = open_rows = 0
    examples = []
    for r in rows:
        ok, _ = is_opportunity(r.title or "", r.summary or "", r.opportunity_url or "",
                               "", curated)
        if not ok:
            continue
        passed += 1
        try:
            closes = parser.parse(r.deadline_raw or "", dayfirst=r.dayfirst) \
                if (r.deadline_raw or "").strip() else None
        except Exception:                                       # noqa: BLE001
            closes = None
        if closes and closes >= today:
            open_rows += 1
            if len(examples) < 3:
                examples.append({"title": (r.title or "")[:140],
                                 "closes": closes.isoformat(),
                                 "url": r.opportunity_url or ""})
    probe = getattr(scraper, "last_probe", {}) or {}
    wall = probe.get("page_wall") or ""
    if open_rows:
        verdict = OPEN
    elif error == "timeout" and not rows:
        verdict = TIMED_OUT
    elif rows:
        verdict = NOT_OPEN
    elif pages == 0 or error or wall == "challenge":
        verdict = UNREADABLE
    else:
        verdict = EMPTY
    detail = []
    if rows:
        detail.append(f"{len(rows)} listing(s) on {pages} page(s), {passed} pass the "
                      f"opportunity filter, {open_rows} close in the future")
    if wall == "challenge":
        detail.append("the site still shows a bot check")
    if error and error != "timeout":
        detail.append(error)
    if error == "timeout":
        detail.append(f"stopped after {settings.source_recheck_source_timeout_s}s")
    if pages == 0 and not error and wall != "challenge":
        detail.append("no page came back")
    return {"verdict": verdict, "found": len(rows), "passed": passed,
            "open": open_rows, "pages": pages, "detail": "; ".join(detail),
            "examples": examples}


async def check_sources(entries: list[dict]) -> list[dict]:
    """Check-only read of each source, one at a time, within the overall limit."""
    from app.scrapers.registry import get_scrapers

    pages = max(1, int(settings.source_recheck_pages))
    per_source = max(30, int(settings.source_recheck_source_timeout_s))
    ends = time.monotonic() + max(5, int(settings.source_recheck_total_minutes)) * 60
    results = []
    for entry in entries:
        out = dict(entry)
        left = ends - time.monotonic()
        if left < 30:
            out.update(verdict=TIMED_OUT, found=0, passed=0, open=0, pages=0,
                       examples=[], detail="not checked: the weekly time limit was reached")
            results.append(out)
            continue
        try:
            scraper = get_scrapers([entry["key"]])[0]
            rows, n, error = await _read(scraper, pages, min(per_source, left))
            out.update(judge(scraper, rows, n, error))
        except Exception as exc:                                # noqa: BLE001
            out.update(verdict=UNREADABLE, found=0, passed=0, open=0, pages=0,
                       examples=[], detail=f"{type(exc).__name__}: {exc}"[:200])
        log.info("[recheck] %s: %s (%s)", entry["source"], out["verdict"], out["detail"])
        results.append(out)
    return results


# ------------------------------------------------------------ email

def _counts(checked: list[dict]) -> dict:
    return {v: sum(1 for c in checked if c["verdict"] == v) for v in _ORDER}


def render_text(report: dict) -> str:
    checked, quiet = report["checked"], report["quiet"]
    c = _counts(checked)
    lines = [
        f"Weekly check of sources not giving leads ({report['date']}).",
        "",
        f"Out of the nightly scrape, read again (check only, nothing saved): {len(checked)}",
        *[f"  {VERDICT_WORDS[v]}: {c[v]}" for v in _ORDER if c[v] or v == OPEN],
        f"In the nightly scrape but no new lead in {report['quiet_days']} days: {len(quiet)}",
    ]
    for v in _ORDER:
        rows = [x for x in checked if x["verdict"] == v]
        if not rows:
            continue
        lines += ["", f"{VERDICT_WORDS[v]} ({len(rows)}):"]
        for x in rows:
            lines.append(f"  - {x['source']} [{x['why']}]: {x['detail'] or '-'}")
            for e in x.get("examples", []):
                lines.append(f"      * {e['title']} (closes {e['closes']}) {e['url']}")
    if quiet:
        lines += ["", f"In the nightly scrape, no new lead in {report['quiet_days']} days "
                      f"({len(quiet)}). These are read every night; listed so none is missed:"]
        for q in quiet:
            lines.append(f"  - {q['source']}: last new lead {q['last_new_lead']}; "
                         f"latest night: {q['last_result']}; live leads {q['live']}"
                         + ("; in review" if q["review"] else ""))
    if c[OPEN]:
        lines += ["", "To switch a source back on: for one switched off in the code, ask "
                      "for its production switch to be turned on; for one paused or "
                      "dropped, set it to active in Directories -> Websites."]
    return "\n".join(lines)


def render_html(report: dict) -> str:
    cell = "padding:4px 10px;border-bottom:1px solid #e3e6e8;text-align:left;vertical-align:top"
    num = cell.replace("text-align:left", "text-align:right")
    checked, quiet = report["checked"], report["quiet"]
    c = _counts(checked)
    out = ['<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1d2125">',
           f"<p>Weekly check of sources not giving leads ({escape(report['date'])}). "
           "Sources out of the nightly scrape were read again in check-only mode: "
           "nothing was saved and nothing was changed.</p>",
           "<table style='border-collapse:collapse'>"]
    stats = [("Out of the nightly scrape, read again", len(checked))]
    stats += [(VERDICT_WORDS[v], c[v]) for v in _ORDER if c[v] or v == OPEN]
    stats.append((f"In the nightly scrape, no new lead in {report['quiet_days']} days",
                  len(quiet)))
    out += [f"<tr><td style='{cell}'>{escape(k)}</td><td style='{num}'><b>{v}</b></td></tr>"
            for k, v in stats]
    out.append("</table>")
    for v in _ORDER:
        rows = [x for x in checked if x["verdict"] == v]
        if not rows:
            continue
        out.append(f"<h3 style='margin:20px 0 6px'>{escape(VERDICT_WORDS[v])} ({len(rows)})</h3>")
        out.append("<table style='border-collapse:collapse;width:100%'>"
                   f"<tr><th style='{cell}'>Source</th><th style='{cell}'>Why it is off</th>"
                   f"<th style='{num}'>Listings</th><th style='{num}'>Open</th>"
                   f"<th style='{cell}'>Details</th></tr>")
        for x in rows:
            ex = "".join(
                f"<br>&bull; <a href='{escape(e['url'])}'>{escape(e['title'])}</a> "
                f"(closes {escape(e['closes'])})" for e in x.get("examples", []))
            out.append(f"<tr><td style='{cell}'>{escape(x['source'])}</td>"
                       f"<td style='{cell}'>{escape(x['why'])}</td>"
                       f"<td style='{num}'>{x['found']}</td><td style='{num}'>{x['open']}</td>"
                       f"<td style='{cell}'>{escape(x['detail'] or '-')}{ex}</td></tr>")
        out.append("</table>")
    if quiet:
        out.append(f"<h3 style='margin:20px 0 6px'>In the nightly scrape, no new lead in "
                   f"{report['quiet_days']} days ({len(quiet)})</h3>"
                   "<p style='margin:0 0 6px;color:#5b636b'>Read every night already; "
                   "listed so none goes unnoticed.</p>")
        out.append("<table style='border-collapse:collapse;width:100%'>"
                   f"<tr><th style='{cell}'>Source</th><th style='{cell}'>Last new lead</th>"
                   f"<th style='{cell}'>Latest night</th><th style='{num}'>Live leads</th></tr>")
        for q in quiet:
            out.append(f"<tr><td style='{cell}'>{escape(q['source'])}"
                       f"{' (in review)' if q['review'] else ''}</td>"
                       f"<td style='{cell}'>{escape(q['last_new_lead'])}</td>"
                       f"<td style='{cell}'>{escape(q['last_result'])}</td>"
                       f"<td style='{num}'>{q['live']}</td></tr>")
        out.append("</table>")
    out.append("</div>")
    return "\n".join(out)


def subject(report: dict) -> str:
    n = _counts(report["checked"])[OPEN]
    return (f"Weekly source check: {n} source(s) have open calls again" if n
            else "Weekly source check: no switched-off source has open calls")


# ------------------------------------------------------------ entry points

async def run_weekly_recheck(only: list[str] | None = None, send: bool = True) -> dict:
    """Build, save and (optionally) email the weekly report. Never saves leads."""
    from app.database.db import session_scope

    with session_scope() as db:
        plan = sources_to_check(db)
    off = plan["off"]
    if only:
        off = [o for o in off if o["key"] in set(only)]
    checked = await check_sources(off)
    report = {"date": datetime.now(timezone.utc).strftime("%d %b %Y"),
              "checked": checked, "quiet": [] if only else plan["quiet"],
              "quiet_days": plan["quiet_days"]}
    try:
        LAST_REPORT.parent.mkdir(parents=True, exist_ok=True)
        LAST_REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    except OSError:
        log.warning("weekly source check: could not save %s", LAST_REPORT)
    if send:
        try:
            from app.services import email_service
            email_service.send_alert(subject=subject(report), body=render_text(report),
                                     html=render_html(report))
        except Exception:                                       # noqa: BLE001
            log.exception("weekly source check email could not be sent")
    return report


async def scheduled_recheck() -> None:
    """Scheduler entry: skipped while a scrape is running."""
    from app.services.scraper_manager import manager
    if manager.state in ("running", "paused", "finalizing", "stopping"):
        log.info("Weekly source check skipped: a scrape is running")
        return
    try:
        await run_weekly_recheck()
    except Exception:                                           # noqa: BLE001
        log.exception("weekly source check failed")
