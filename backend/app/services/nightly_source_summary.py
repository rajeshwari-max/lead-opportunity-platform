"""Every source on the platform, and what each one gave in the nightly run.

Added to the morning "Nightly scrape report" email. The report used to list
only the failed sources, so it could not answer the questions people actually
ask: how many sources does the platform have, how many of them are giving
leads, and how many are giving nothing?

Every registered source lands in exactly one group:

  new_leads    read the site and stored at least one new lead
  no_new       read the site and found listings, but every one was already
               stored, already closed, or not an opportunity
  empty        read the site and found nothing on it
  failed       could not read the site (blocked, page did not load, layout
               changed, stuck, error ...)
  stopped      stopped part-way (the run was stopped or ran out of time)
  not_scraped  not part of the run: held out of production, paused or dropped
               in Directories, or the run ended before it was reached

"Yielding results" = new_leads + no_new (the site gave listings). "Not giving
anything" = empty + failed. Built from the scrape_runs table, not from the
in-memory progress, so the email is complete even after a restart.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

from sqlalchemy import func, select

GROUPS = (
    ("new_leads", "Found new leads"),
    ("no_new", "Found listings, but nothing new (already stored, closed or not an opportunity)"),
    ("empty", "Read the site but found nothing on it"),
    ("failed", "Failed: could not read the site"),
    ("stopped", "Stopped part-way"),
    ("not_scraped", "Not scraped in this run"),
)

_REASON = {
    "blocked": "blocked by the site",
    "no_fetch": "the page did not load",
    "parse_zero": "the page loaded but nothing was found on it",
    "structure_changed": "the page layout changed",
    "auth_required": "sign-in needed",
    "session_expired": "the saved sign-in expired",
    "timed_out": "ran out of time",
    "crashed": "error while scraping",
    "cancelled": "stopped",
    "stale_run_recovered": "the server restarted while it was running",
    "confirmed_empty": "no open calls on the site right now",
}


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _short(text: str, limit: int = 200) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def build(db, since: datetime | None = None) -> dict:
    """Group every registered source by what its latest run since `since` gave."""
    import app.scrapers  # noqa: F401  (registers every source)
    from app.database.models import DirectoryEntry, Opportunity, ScrapeRun
    from app.scrapers.registry import SCRAPER_REGISTRY
    from app.services.actionable import strict_actionable_clause
    from app.services.source_manifest import disabled_sources

    since = _naive_utc(since) - timedelta(minutes=5) if since else \
        datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
    names = {key: (getattr(cls, "display_name", "") or key)
             for key, cls in SCRAPER_REGISTRY.items()}
    held_out = disabled_sources(names)
    directory: dict[str, str] = {}
    for scope, status in db.execute(
            select(DirectoryEntry.scope, DirectoryEntry.status)
            .where(DirectoryEntry.kind == "website", DirectoryEntry.scope != "")).all():
        if status in ("paused", "dropped") or scope not in directory:
            directory[scope] = status

    latest: dict[str, ScrapeRun] = {}
    for run in db.scalars(select(ScrapeRun).where(
            ScrapeRun.source_key.in_(list(names)), ScrapeRun.started_at >= since,
            ScrapeRun.status != "running").order_by(ScrapeRun.started_at.desc())):
        latest.setdefault(run.source_key, run)

    live = dict(db.execute(
        select(Opportunity.source_website, func.count())
        .where(strict_actionable_clause())
        .group_by(Opportunity.source_website)).all())

    rows = []
    for key, name in names.items():
        run = latest.get(key)
        row = {"key": key, "source": name, "live": int(live.get(name, 0)),
               "found": 0, "new": 0, "detail": ""}
        if run is None:
            row["group"] = "not_scraped"
            if key in held_out:
                row["detail"] = "held out of production: " + _short(
                    held_out[key].splitlines()[0], 140)
            elif directory.get(key) in ("paused", "dropped"):
                row["detail"] = f"{directory[key]} in Directories"
            else:
                row["detail"] = "did not run: the run ended before it was reached"
        else:
            found, new = int(run.found or 0), int(run.saved or 0)
            row.update(found=found, new=new)
            outcome = (run.outcome or "").strip()
            message = _short(run.error_message or "")
            if outcome in ("cancelled", "timed_out") or run.status == "stopped":
                row["group"] = "stopped"
                row["detail"] = ". ".join(p for p in (_REASON.get(outcome, ""), message) if p)
            elif run.status == "failed" or outcome not in (
                    "", "success_with_results", "success_no_new", "confirmed_empty"):
                row["group"] = "failed"
                row["detail"] = ". ".join(
                    p for p in (_REASON.get(outcome, outcome.replace("_", " ")), message) if p)
            elif new:
                row["group"] = "new_leads"
                row["detail"] = f"{found} found, {new} new"
            elif found:
                row["group"] = "no_new"
                parts = [f"{int(run.duplicates or 0)} already stored",
                         f"{int(run.skipped_expired or 0)} closed",
                         f"{int(run.rejected or 0)} not an opportunity"]
                row["detail"] = f"{found} found: " + ", ".join(parts)
            else:
                row["group"] = "empty"
                row["detail"] = _REASON.get(outcome, "") or "nothing listed on the site"
        rows.append(row)

    groups = {g: sorted((r for r in rows if r["group"] == g),
                        key=lambda r: (-r["new"], -r["found"], r["source"].lower()))
              for g, _ in GROUPS}
    counts = {g: len(v) for g, v in groups.items()}
    scraped = len(rows) - counts["not_scraped"]
    return {
        "total": len(rows),
        "scraped": scraped,
        "counts": counts,
        "yielding": counts["new_leads"] + counts["no_new"],
        "nothing": counts["empty"] + counts["failed"],
        "groups": groups,
        "new_total": sum(r["new"] for r in rows),
        "live_total": sum(r["live"] for r in rows),
    }


def _not_scraped_breakdown(summary: dict) -> str:
    rows = summary["groups"]["not_scraped"]
    held = sum(r["detail"].startswith("held out") for r in rows)
    directory = sum(r["detail"].endswith("in Directories") for r in rows)
    reached = len(rows) - held - directory
    parts = [f"{held} held out of production" if held else "",
             f"{directory} paused or dropped in Directories" if directory else "",
             f"{reached} not reached before the run ended" if reached else ""]
    return ", ".join(p for p in parts if p)


def overview_lines(summary: dict) -> list[str]:
    c = summary["counts"]
    lines = [
        f"Sources on the platform: {summary['total']}",
        f"  Scraped in this run: {summary['scraped']}",
        f"    Found new leads: {c['new_leads']}",
        f"    Found listings, nothing new: {c['no_new']}",
        f"    Found nothing on the site: {c['empty']}",
        f"    Failed (could not read the site): {c['failed']}",
    ]
    if c["stopped"]:
        lines.append(f"    Stopped part-way: {c['stopped']}")
    lines.append(f"  Not scraped: {c['not_scraped']}"
                 + (f" ({_not_scraped_breakdown(summary)})" if c["not_scraped"] else ""))
    lines += [
        "",
        f"Giving results: {summary['yielding']} of {summary['scraped']} scraped sources "
        f"returned listings ({c['new_leads']} of them with new leads).",
        f"Giving nothing: {summary['nothing']} ({c['empty']} found nothing, "
        f"{c['failed']} failed).",
        f"Live leads on the dashboard from these sources: {summary['live_total']}.",
    ]
    return lines


def render_text(summary: dict) -> str:
    lines = overview_lines(summary)
    for group, title in GROUPS:
        rows = summary["groups"][group]
        if not rows:
            continue
        lines += ["", f"{title} ({len(rows)}):"]
        for r in rows:
            lines.append(f"  - {r['source']}: {r['detail']} | live leads: {r['live']}")
    return "\n".join(lines)


def render_html(summary: dict, intro: list[str]) -> str:
    """The same report as a readable HTML email (tables per group)."""
    cell = "padding:4px 10px;border-bottom:1px solid #e3e6e8;text-align:left;vertical-align:top"
    num = cell.replace("text-align:left", "text-align:right")
    out = ['<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1d2125">']
    out += [f"<p style='margin:0 0 6px'>{escape(line)}</p>" for line in intro if line]
    c = summary["counts"]
    stats = [
        ("Sources on the platform", summary["total"]),
        ("Scraped in this run", summary["scraped"]),
        ("Found new leads", c["new_leads"]),
        ("Found listings, nothing new", c["no_new"]),
        ("Found nothing on the site", c["empty"]),
        ("Failed (could not read the site)", c["failed"]),
        ("Stopped part-way", c["stopped"]),
        ("Not scraped", c["not_scraped"]),
        ("Giving results (returned listings)", summary["yielding"]),
        ("Giving nothing (empty or failed)", summary["nothing"]),
        ("New leads saved", summary["new_total"]),
        ("Live leads on the dashboard", summary["live_total"]),
    ]
    out.append("<h3 style='margin:18px 0 6px'>Summary</h3>")
    out.append("<table style='border-collapse:collapse'>")
    out += [f"<tr><td style='{cell}'>{escape(k)}</td><td style='{num}'><b>{v}</b></td></tr>"
            for k, v in stats if not (k == "Stopped part-way" and not v)]
    out.append("</table>")
    if c["not_scraped"]:
        out.append(f"<p style='margin:6px 0;color:#5b636b'>Not scraped: "
                   f"{escape(_not_scraped_breakdown(summary))}.</p>")
    for group, title in GROUPS:
        rows = summary["groups"][group]
        if not rows:
            continue
        out.append(f"<h3 style='margin:20px 0 6px'>{escape(title)} ({len(rows)})</h3>")
        out.append("<table style='border-collapse:collapse;width:100%'>")
        out.append(f"<tr><th style='{cell}'>Source</th><th style='{num}'>Found</th>"
                   f"<th style='{num}'>New</th><th style='{num}'>Live leads</th>"
                   f"<th style='{cell}'>Details</th></tr>")
        for r in rows:
            out.append(
                f"<tr><td style='{cell}'>{escape(r['source'])}</td>"
                f"<td style='{num}'>{r['found']}</td><td style='{num}'>{r['new']}</td>"
                f"<td style='{num}'>{r['live']}</td>"
                f"<td style='{cell}'>{escape(r['detail'])}</td></tr>")
        out.append("</table>")
    out.append("</div>")
    return "\n".join(out)
