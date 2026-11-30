"""Where each source website stands, and the review -> drop routine.

Directories -> Websites shows, for every website with a scraper, its last run,
how many runs in a row found nothing, and when it last found anything. A
website that keeps finding nothing goes through two steps:

  1. Review (automatic). After LOP_SOURCE_AUTO_REVIEW_AFTER_RUNS finished runs
     in a row with nothing found (default 5), an "active" website is moved to
     "review", with a note in its history. Review does not stop it being
     scraped: it is a flag for a person. If it finds results again while in a
     review the platform started, it goes back to "active" by itself.
  2. Drop (a person decides). After LOP_SOURCE_SUGGEST_DROP_AFTER_DAYS in
     review (default 14) with still nothing found, the website is marked
     "Suggested: drop". An admin drops it from Directories with a reason;
     dropped websites are left out of scraping. Nothing is dropped
     automatically.

A run counts as "nothing found" when it finished with found = 0, whatever the
reason (site empty, blocked, or our reader broken): to the team it is the same
"nothing came out".
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app.core.config import settings
from app.database.models import DirectoryEntry, DirectoryEvent, ScrapeRun

log = logging.getLogger("scraper")

PLATFORM = "platform"
AUTO_REVIEW = "auto_review"
AUTO_RESTORED = "auto_restored"
_HISTORY_RUNS = 60


def _today() -> date:
    from app.services.actionable import application_today
    return application_today()


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def run_standing(db, keys: set[str]) -> dict[str, dict]:
    """Per source key: last run, last found, empty runs in a row, last found at."""
    out: dict[str, dict] = {}
    if not keys:
        return out
    rows = db.execute(
        select(ScrapeRun.source_key, ScrapeRun.started_at, ScrapeRun.found)
        .where(ScrapeRun.source_key.in_(keys), ScrapeRun.status != "running")
        .order_by(ScrapeRun.source_key, ScrapeRun.started_at.desc())
    ).all()
    for key, started, found in rows:
        s = out.setdefault(key, {"runs_seen": 0, "last_run": None, "last_found": None,
                                 "empty_streak": 0, "last_found_at": None, "_streak_open": True})
        if s["runs_seen"] >= _HISTORY_RUNS:
            continue
        s["runs_seen"] += 1
        if s["last_run"] is None:
            s["last_run"], s["last_found"] = _utc(started), int(found or 0)
        if (found or 0) > 0:
            if s["last_found_at"] is None:
                s["last_found_at"] = _utc(started)
            s["_streak_open"] = False
        elif s["_streak_open"]:
            s["empty_streak"] += 1
    for s in out.values():
        s.pop("_streak_open", None)
    return out


def _auto_review_since(db, entry_ids: list[int]) -> dict[int, datetime]:
    """Entry id -> when the platform last moved it to review (if that is the
    latest status change, i.e. no person has changed its status since)."""
    since: dict[int, datetime] = {}
    if not entry_ids:
        return since
    events = db.execute(
        select(DirectoryEvent.entry_id, DirectoryEvent.action, DirectoryEvent.created_at)
        .where(DirectoryEvent.entry_id.in_(entry_ids),
               DirectoryEvent.action.in_([AUTO_REVIEW, AUTO_RESTORED, "updated", "created"]))
        .order_by(DirectoryEvent.entry_id, DirectoryEvent.created_at.desc(), DirectoryEvent.id.desc())
    ).all()
    seen: set[int] = set()
    for entry_id, action, created in events:
        if entry_id in seen:
            continue
        seen.add(entry_id)
        if action == AUTO_REVIEW:
            since[entry_id] = _utc(created)
    return since


def standing_for(db, entries: list[DirectoryEntry]) -> dict[int, dict]:
    """What Directories shows per website: the run figures plus the review flags."""
    keyed = [e for e in entries if e.kind == "website" and e.scope]
    runs = run_standing(db, {e.scope for e in keyed})
    auto = _auto_review_since(db, [e.id for e in keyed])
    now = datetime.now(timezone.utc)
    out: dict[int, dict] = {}
    for e in keyed:
        r = runs.get(e.scope, {})
        last_found_at = r.get("last_found_at")
        auto_since = auto.get(e.id) if e.status == "review" else None
        days_in_review = (now - auto_since).days if auto_since else None
        found_since_review = bool(auto_since and last_found_at and last_found_at > auto_since)
        out[e.id] = {
            "last_run": r.get("last_run"),
            "last_found": r.get("last_found"),
            "empty_streak": r.get("empty_streak", 0),
            "last_found_at": last_found_at,
            "days_since_found": (now - last_found_at).days if last_found_at else None,
            "auto_review_since": auto_since,
            "suggest_drop": bool(
                auto_since and not found_since_review
                and days_in_review is not None
                and days_in_review >= settings.source_suggest_drop_after_days),
        }
    return out


def apply_auto_review(db) -> dict[str, int]:
    """Daily: move long-silent active websites to review; restore the ones the
    platform moved there that have found results again."""
    threshold = max(1, int(settings.source_auto_review_after_runs))
    entries = list(db.scalars(select(DirectoryEntry).where(
        DirectoryEntry.kind == "website", DirectoryEntry.scope != "",
        DirectoryEntry.status.in_(["active", "review"]))))
    runs = run_standing(db, {e.scope for e in entries})
    auto = _auto_review_since(db, [e.id for e in entries if e.status == "review"])
    moved = restored = 0
    now = datetime.now(timezone.utc)
    for e in entries:
        r = runs.get(e.scope)
        if not r:
            continue
        if e.status == "active" and r["empty_streak"] >= threshold:
            e.status = "review"
            e.review_date = _today() + timedelta(days=settings.source_suggest_drop_after_days)
            _event(db, e, AUTO_REVIEW,
                   f"Moved to review automatically: nothing found in the last "
                   f"{r['empty_streak']} runs.", now)
            moved += 1
        elif e.status == "review" and e.id in auto and r.get("last_found_at") \
                and r["last_found_at"] > auto[e.id]:
            e.status = "active"
            e.review_date = None
            _event(db, e, AUTO_RESTORED,
                   f"Back to active automatically: found {r['last_found']} on the latest runs.", now)
            restored += 1
    db.commit()
    if moved or restored:
        log.info("Source standing: %s moved to review, %s restored to active", moved, restored)
    return {"moved_to_review": moved, "restored": restored}


def _event(db, entry: DirectoryEntry, action: str, note: str, now: datetime) -> None:
    entry.updated_at = now
    entry.updated_by = PLATFORM
    db.add(DirectoryEvent(entry_id=entry.id, action=action, actor=PLATFORM, note=note,
                          payload="{}", created_at=now))


def run_daily_review() -> dict[str, int]:
    """Scheduler entry point."""
    if not settings.source_auto_review_enabled:
        return {"moved_to_review": 0, "restored": 0}
    from app.database.db import session_scope
    with session_scope() as db:
        return apply_auto_review(db)
