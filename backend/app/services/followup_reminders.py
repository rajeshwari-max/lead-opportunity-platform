"""Email people when a lead they saved is due to be brought back.

"+ Add lead" (and any saved lead) can carry a "Bring this lead back on" date
(ApplicationJourney.next_action_date). On that date the lead already shows in
My leads -> Follow-ups due, but only if the person opens the dashboard. This
job, run each morning, emails each person the leads that come back to them that
day, with a link to open each one.

Rules:
  * Only saved leads, only people who are still active team members.
  * Each lead is emailed once, on its date. If the server was down on a
    morning, the next run also covers the days it missed (the last date
    covered is kept in backend/data/followup_reminders.json), so no date is
    skipped and none is sent twice.
  * Older overdue follow-ups are not re-sent every day; they stay in
    Follow-ups due on the dashboard.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import date, timedelta
from html import escape

from sqlalchemy import func, select

from app.core.config import BASE_DIR, settings
from app.database.db import session_scope
from app.database.models import ApplicationJourney, Opportunity, TeamMember

log = logging.getLogger("scraper")

STATE_FILE = BASE_DIR / "data" / "followup_reminders.json"


def _today() -> date:
    from app.services.actionable import application_today
    return application_today()


def _last_covered() -> date | None:
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("last_date")
        return date.fromisoformat(raw) if raw else None
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def _save_covered(day: date) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"last_date": day.isoformat()}), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _lead_url(opportunity_id: int) -> str:
    base = (settings.dashboard_url or settings.public_base_url).rstrip("/")
    if settings.workspace_enabled:
        return f"{base}/?view=workspace&opportunity={opportunity_id}"
    return f"{base}/"


def due_by_owner(start: date, end: date) -> dict[str, list[dict]]:
    """Saved leads whose bring-back date falls in [start, end], per active person."""
    with session_scope() as db:
        active = {e.strip().lower() for e in db.scalars(
            select(TeamMember.email).where(TeamMember.active.is_(True)))}
        rows = db.execute(
            select(ApplicationJourney, Opportunity)
            .join(Opportunity, Opportunity.id == ApplicationJourney.opportunity_id)
            .where(ApplicationJourney.saved.is_(True),
                   ApplicationJourney.next_action_date >= start,
                   ApplicationJourney.next_action_date <= end)
            .order_by(func.lower(ApplicationJourney.owner), ApplicationJourney.next_action_date)
        ).all()
        out: dict[str, list[dict]] = defaultdict(list)
        for journey, opp in rows:
            owner = (journey.owner or "").strip().lower()
            if owner not in active:
                continue
            out[owner].append({
                "opportunity_id": opp.id,
                "title": opp.title,
                "organization": opp.organization or "",
                "deadline": opp.deadline,
                "next_action": journey.next_action or "",
                "bring_back_on": journey.next_action_date,
                "stage": journey.stage,
            })
    return dict(out)


def _mail(items: list[dict]) -> tuple[str, str, str]:
    n = len(items)
    subject = f"{n} lead{'s' if n != 1 else ''} to bring back today"
    text = ["Hello,", "",
            f"You asked to be reminded about {'these leads' if n != 1 else 'this lead'} today:", ""]
    rows = []
    for it in items:
        deadline = it["deadline"].strftime("%d %b %Y") if it["deadline"] else "not set"
        action = it["next_action"] or "Review this lead"
        text += [f"- {it['title']}",
                 f"  Next action: {action}",
                 f"  Deadline: {deadline}",
                 f"  Open: {_lead_url(it['opportunity_id'])}", ""]
        rows.append(
            f"<tr><td style='padding:8px 10px;border-bottom:1px solid #dce4f1'>"
            f"<a href='{escape(_lead_url(it['opportunity_id']))}' style='color:#2458d9;font-weight:bold'>"
            f"{escape(it['title'])}</a>"
            + (f"<br><span style='color:#61718a;font-size:12px'>{escape(it['organization'])}</span>"
               if it["organization"] else "")
            + f"</td><td style='padding:8px 10px;border-bottom:1px solid #dce4f1'>{escape(action)}</td>"
            f"<td style='padding:8px 10px;border-bottom:1px solid #dce4f1;white-space:nowrap'>"
            f"{escape(deadline)}</td></tr>")
    text += ["They are also listed in My leads -> Follow-ups due on the dashboard.",
             "To change the date, open the lead in My workspace and edit its next action."]
    html = f"""<div style="font-family:Arial,sans-serif;color:#193052;max-width:720px">
<p>You asked to be reminded about {'these leads' if n != 1 else 'this lead'} today:</p>
<table style="border-collapse:collapse;font-size:13.5px">
<tr style="background:#2458d9;color:#fff"><th style="padding:8px 10px;text-align:left">Lead</th>
<th style="padding:8px 10px;text-align:left">Next action</th><th style="padding:8px 10px;text-align:left">Deadline</th></tr>
{''.join(rows)}</table>
<p style="font-size:12px;color:#61718a">They are also listed in My leads &rarr; Follow-ups due on the dashboard.
To change the date, open the lead in My workspace and edit its next action.</p></div>"""
    return subject, "\n".join(text), html


def send_followup_reminders(today: date | None = None) -> dict[str, int]:
    """Morning job: one email per person whose saved leads come back today."""
    if not settings.followup_reminder_enabled:
        return {"emails": 0, "leads": 0}
    from app.services.email_service import is_configured, send_alert

    today = today or _today()
    last = _last_covered()
    if last is not None and last >= today:
        return {"emails": 0, "leads": 0}          # already done today
    # Cover the days since the last run (at most a week back), so a missed
    # morning is caught up the next day and nothing is sent twice.
    start = max(last + timedelta(days=1), today - timedelta(days=6)) if last else today
    if not is_configured():
        log.warning("Follow-up reminders not sent: email (SMTP) is not configured")
        return {"emails": 0, "leads": 0}
    emails = leads = 0
    for owner, items in due_by_owner(start, today).items():
        subject, text, html = _mail(items)
        try:
            send_alert(subject, text, to=owner, html=html)
        except Exception:
            log.exception("Follow-up reminder to %s failed", owner)
            continue
        emails += 1
        leads += len(items)
    _save_covered(today)
    log.info("Follow-up reminders: %s email(s), %s lead(s) for %s..%s",
             emails, leads, start, today)
    return {"emails": emails, "leads": leads}
