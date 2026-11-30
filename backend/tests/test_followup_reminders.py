"""Leads saved with a "Bring this lead back on" date are emailed to their
owner on that date: once, catching up missed mornings, never twice."""
from contextlib import contextmanager
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.models import ApplicationJourney, Base, Opportunity, TeamMember
from app.services import followup_reminders as fr

TODAY = date(2026, 12, 1)


@pytest.fixture
def env(tmp_path, monkeypatch):
    from app.services import email_service
    engine = create_engine(f"sqlite:///{tmp_path / 'r.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([
            TeamMember(name="Anne", email="anne@example.org", active=True),
            TeamMember(name="Gone", email="gone@example.org", active=False),
        ])
        for i, title in enumerate(["Due today", "Due yesterday", "Due next week",
                                   "Unsaved", "Old overdue", "Inactive owner"], start=1):
            db.add(Opportunity(id=i, unique_id=f"u{i}", title=title, organization="Org",
                               source_website="Manual entry"))
        db.add_all([
            ApplicationJourney(owner="anne@example.org", opportunity_id=1, next_action="Check call",
                               next_action_date=TODAY),
            ApplicationJourney(owner="anne@example.org", opportunity_id=2, next_action_date=date(2026, 11, 30)),
            ApplicationJourney(owner="anne@example.org", opportunity_id=3, next_action_date=date(2026, 12, 8)),
            ApplicationJourney(owner="anne@example.org", opportunity_id=4, saved=False, next_action_date=TODAY),
            ApplicationJourney(owner="anne@example.org", opportunity_id=5, next_action_date=date(2026, 10, 1)),
            ApplicationJourney(owner="gone@example.org", opportunity_id=6, next_action_date=TODAY),
        ])
        db.commit()

    @contextmanager
    def scope():
        with Session(engine) as db:
            yield db

    sent = []
    monkeypatch.setattr(fr, "session_scope", scope)
    monkeypatch.setattr(fr, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(fr.settings, "followup_reminder_enabled", True)
    monkeypatch.setattr(fr.settings, "dashboard_url", "https://leads.example.org")
    monkeypatch.setattr(email_service, "is_configured", lambda: True)
    monkeypatch.setattr(email_service, "send_alert",
                        lambda subject, body, to=None, html=None, attachments=None:
                        sent.append({"to": to, "subject": subject, "body": body, "html": html}))
    return sent


def _titles(mail):
    return [line[2:] for line in mail["body"].splitlines() if line.startswith("- ")]


def test_first_run_emails_only_todays_leads_to_active_owners(env):
    result = fr.send_followup_reminders(TODAY)
    assert result == {"emails": 1, "leads": 1}
    (mail,) = env
    assert mail["to"] == "anne@example.org"
    assert mail["subject"] == "1 lead to bring back today"
    assert _titles(mail) == ["Due today"]
    assert "Next action: Check call" in mail["body"]
    assert "Open: https://leads.example.org/?view=workspace&opportunity=1" in mail["body"]
    assert "https://leads.example.org/?view=workspace&amp;opportunity=1" in mail["html"]


def test_same_day_is_never_sent_twice(env):
    fr.send_followup_reminders(TODAY)
    assert fr.send_followup_reminders(TODAY) == {"emails": 0, "leads": 0}
    assert len(env) == 1


def test_a_missed_morning_is_caught_up_next_day(env):
    fr._save_covered(date(2026, 11, 29))          # ran on 29th; server down on 30th
    fr.send_followup_reminders(TODAY)
    (mail,) = env
    assert _titles(mail) == ["Due yesterday", "Due today"]
    assert mail["subject"] == "2 leads to bring back today"


def test_old_overdue_and_future_dates_are_not_emailed(env):
    fr._save_covered(date(2026, 9, 1))            # very old state: look back a week at most
    fr.send_followup_reminders(TODAY)
    titles = _titles(env[0])
    assert "Old overdue" not in titles and "Due next week" not in titles


def test_switched_off_sends_nothing(env, monkeypatch):
    monkeypatch.setattr(fr.settings, "followup_reminder_enabled", False)
    assert fr.send_followup_reminders(TODAY) == {"emails": 0, "leads": 0} and env == []
