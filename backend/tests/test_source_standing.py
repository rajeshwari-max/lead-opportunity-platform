"""Websites that keep finding nothing move to review automatically, are
flagged "Suggested: drop" after two weeks there, and are never dropped
automatically. One that finds results again goes back to active."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database.models import Base, DirectoryEntry, DirectoryEvent, ScrapeRun
from app.services import source_standing as ss


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(ss.settings, "source_auto_review_after_runs", 5)
    monkeypatch.setattr(ss.settings, "source_suggest_drop_after_days", 14)
    engine = create_engine(f"sqlite:///{tmp_path / 's.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _site(db, key, status="active"):
    e = DirectoryEntry(kind="website", key=key, name=key.title(), scope=key, status=status)
    db.add(e)
    db.commit()
    return e


def _runs(db, key, founds, start_days_ago=20):
    """founds oldest -> newest, one run per day."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for i, found in enumerate(founds):
        db.add(ScrapeRun(source_website=key, source_key=key, found=found, status="completed",
                         started_at=now - timedelta(days=start_days_ago - i)))
    db.commit()


def test_standing_counts_empty_runs_in_a_row(db):
    _site(db, "quiet")
    _runs(db, "quiet", [12, 9, 0, 0, 0])
    s = ss.run_standing(db, {"quiet"})["quiet"]
    assert s["empty_streak"] == 3 and s["last_found"] == 0
    assert s["last_found_at"] is not None


def test_five_empty_runs_move_an_active_site_to_review(db):
    quiet, busy = _site(db, "quiet"), _site(db, "busy")
    _runs(db, "quiet", [7, 0, 0, 0, 0, 0])
    _runs(db, "busy", [3, 0, 0, 0, 4])
    assert ss.apply_auto_review(db) == {"moved_to_review": 1, "restored": 0}
    db.refresh(quiet), db.refresh(busy)
    assert quiet.status == "review" and busy.status == "active"
    event = db.scalar(select(DirectoryEvent).where(DirectoryEvent.entry_id == quiet.id))
    assert event.action == "auto_review" and event.actor == "platform"
    assert "nothing found in the last 5 runs" in event.note
    assert ss.apply_auto_review(db)["moved_to_review"] == 0      # not twice


def test_suggest_drop_after_two_weeks_in_review_but_never_drops(db):
    quiet = _site(db, "quiet")
    _runs(db, "quiet", [0] * 6)
    ss.apply_auto_review(db)
    flags = ss.standing_for(db, [quiet])[quiet.id]
    assert flags["auto_review_since"] and not flags["suggest_drop"]
    ev = db.scalar(select(DirectoryEvent).where(DirectoryEvent.entry_id == quiet.id))
    ev.created_at = datetime.now(timezone.utc) - timedelta(days=15)
    db.commit()
    assert ss.standing_for(db, [quiet])[quiet.id]["suggest_drop"] is True
    ss.apply_auto_review(db)
    db.refresh(quiet)
    assert quiet.status == "review"                                  # a person drops it


def test_a_site_that_finds_results_again_goes_back_to_active(db):
    quiet = _site(db, "quiet")
    _runs(db, "quiet", [0] * 6, start_days_ago=10)
    ss.apply_auto_review(db)
    db.add(ScrapeRun(source_website="quiet", source_key="quiet", found=8, status="completed",
                     started_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)))
    db.commit()
    assert ss.apply_auto_review(db)["restored"] == 1
    db.refresh(quiet)
    assert quiet.status == "active"


def test_a_person_set_review_is_left_alone(db):
    held = _site(db, "held", status="review")
    db.add(DirectoryEvent(entry_id=held.id, action="updated", actor="admin@example.org"))
    db.commit()
    _runs(db, "held", [0, 0, 5])
    assert ss.apply_auto_review(db) == {"moved_to_review": 0, "restored": 0}
    assert ss.standing_for(db, [held])[held.id]["suggest_drop"] is False


def test_paused_or_dropped_sites_are_not_touched(db):
    paused = _site(db, "paused", status="paused")
    _runs(db, "paused", [0] * 8)
    ss.apply_auto_review(db)
    db.refresh(paused)
    assert paused.status == "paused"
