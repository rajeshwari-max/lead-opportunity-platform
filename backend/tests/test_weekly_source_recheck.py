"""Weekly check of sources not giving leads: switched-off sources are read
again in check-only mode (nothing saved); quiet nightly sources are listed."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.scrapers  # noqa: F401
from app.database.models import Base, DirectoryEntry, ScrapeRun
from app.schemas.opportunity import RawOpportunity
from app.scrapers.registry import SCRAPER_REGISTRY
from app.services import weekly_source_recheck as wsr

NOW = datetime.now(timezone.utc).replace(tzinfo=None)
TODAY = date(2026, 12, 13)


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'w.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _enabled():
    from app.services.source_manifest import disabled_sources
    held = disabled_sources(SCRAPER_REGISTRY)
    return [k for k in SCRAPER_REGISTRY if k not in held]


def _row(title, deadline=""):
    return RawOpportunity(title=title, deadline_raw=deadline, source_website="X",
                          opportunity_url="https://example.org/calls/" + title[:10].replace(" ", "-"),
                          summary="Open call for proposals from NGOs. Grant funding available.")


class _Scraper:
    curated = True
    last_probe: dict = {}


# ------------------------------------------------------------ which sources

def test_switched_off_and_dropped_sources_are_read_again(db):
    a = _enabled()[0]
    db.add(DirectoryEntry(kind="website", key=a, name=a, scope=a, status="dropped"))
    db.commit()
    plan = wsr.sources_to_check(db)
    off = {o["key"]: o["why"] for o in plan["off"]}
    assert off[a] == "dropped in Directories"
    assert off["devex"].startswith("switched off in the code")
    assert "doen_foundation" in off and "cjrf" in off
    assert a not in {q["key"] for q in plan["quiet"]}


def test_nightly_sources_without_a_new_lead_in_a_week_are_listed(db):
    busy, quiet, never = _enabled()[:3]
    db.add(ScrapeRun(source_website=busy, source_key=busy, status="completed",
                     found=20, saved=3, started_at=NOW - timedelta(days=2)))
    db.add(ScrapeRun(source_website=quiet, source_key=quiet, status="completed",
                     found=9, saved=4, started_at=NOW - timedelta(days=30)))
    db.add(ScrapeRun(source_website=quiet, source_key=quiet, status="completed",
                     outcome="success_no_new", found=9, saved=0,
                     started_at=NOW - timedelta(days=1)))
    db.commit()
    quiet_rows = {q["key"]: q for q in wsr.sources_to_check(db)["quiet"]}
    assert busy not in quiet_rows
    assert quiet_rows[quiet]["days_since_new"] == 30
    assert "found 9, new 0" in quiet_rows[quiet]["last_result"]
    assert quiet_rows[never]["last_new_lead"] == "never"


# ------------------------------------------------------------ the verdict

def test_a_call_closing_in_the_future_means_open_again():
    rows = [_row("Call for proposals: community health grants 2027", "31 Jan 2027"),
            _row("Call for proposals: water grants 2025", "31 Jan 2025")]
    out = wsr.judge(_Scraper(), rows, 1, "", today=TODAY)
    assert out["verdict"] == wsr.OPEN and out["open"] == 1
    assert out["examples"][0]["closes"] == "2027-01-31"


def test_past_grants_only_are_not_open():
    rows = [_row("Call for proposals: water grants 2025", "31 Jan 2025"),
            _row("Grant awarded to Example Trust")]
    out = wsr.judge(_Scraper(), rows, 1, "", today=TODAY)
    assert out["verdict"] == wsr.NOT_OPEN and out["open"] == 0


def test_blocked_empty_and_timed_out_reads():
    blocked = _Scraper()
    blocked.last_probe = {"page_wall": "challenge"}
    assert wsr.judge(blocked, [], 1, "", today=TODAY)["verdict"] == wsr.UNREADABLE
    assert wsr.judge(_Scraper(), [], 0, "", today=TODAY)["verdict"] == wsr.UNREADABLE
    assert wsr.judge(_Scraper(), [], 1, "", today=TODAY)["verdict"] == wsr.EMPTY
    assert wsr.judge(_Scraper(), [], 0, "timeout", today=TODAY)["verdict"] == wsr.TIMED_OUT


# ------------------------------------------------------------ check only

class _FakeCrawler(_Scraper):
    def __init__(self, rows):
        self.rows = rows

    async def crawl(self, stop, pause, progress):
        for batch in self.rows:
            if stop.is_set():
                return
            yield batch


def test_the_check_reads_pages_but_never_saves(monkeypatch):
    from app.scrapers import registry
    from app.services.scraper_manager import ScraperManager

    def no_saving(*a, **k):
        raise AssertionError("the weekly check must not store anything")
    monkeypatch.setattr(ScraperManager, "_ingest", no_saving)
    pages = [[_row("Call for proposals: community health grants 2099", "31 Jan 2099")]] * 5
    monkeypatch.setattr(registry, "get_scrapers", lambda names: [_FakeCrawler(pages)])
    monkeypatch.setattr(wsr.settings, "source_recheck_pages", 3)
    out = asyncio.run(wsr.check_sources([{"key": "cjrf", "source": "CJRF", "why": "x"}]))
    assert out[0]["pages"] == 3 and out[0]["found"] == 3
    assert out[0]["verdict"] == wsr.OPEN


def test_report_is_saved_and_emailed(db, monkeypatch, tmp_path):
    from app.database import db as db_mod
    from app.scrapers import registry
    from app.services import email_service

    @contextmanager
    def scope():
        yield db
    monkeypatch.setattr(db_mod, "session_scope", scope)
    monkeypatch.setattr(wsr, "LAST_REPORT", tmp_path / "last.json")
    monkeypatch.setattr(registry, "get_scrapers", lambda names: [_FakeCrawler([[]])])
    sent = []
    monkeypatch.setattr(email_service, "send_alert",
                        lambda subject, body, to=None, html=None: sent.append((subject, body, html)))
    report = asyncio.run(wsr.run_weekly_recheck())
    assert (tmp_path / "last.json").exists()
    subject, body, html = sent[0]
    assert subject == "Weekly source check: no switched-off source has open calls"
    assert "Out of the nightly scrape, read again (check only, nothing saved)" in body
    assert f"no new lead in {report['quiet_days']} days" in body
    assert "<table" in html and "Doen Foundation" in html
