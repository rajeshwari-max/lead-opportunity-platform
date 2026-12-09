"""The morning report lists every source on the platform and what each gave:
new leads, listings but nothing new, nothing found, failed, not scraped."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.scrapers  # noqa: F401
from app.database.models import Base, DirectoryEntry, ScrapeRun
from app.scrapers.registry import SCRAPER_REGISTRY
from app.services import nightly_source_summary as nss

START = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=8)


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'n.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _run(db, key, minutes=10, **kw):
    defaults = dict(source_website=key, source_key=key, status="completed",
                    started_at=START + timedelta(minutes=minutes))
    defaults.update(kw)
    db.add(ScrapeRun(**defaults))
    db.commit()


def _keys():
    return [k for k in SCRAPER_REGISTRY if k not in ("devex",)]


def test_every_source_lands_in_exactly_one_group(db):
    a, b, c, d, e = _keys()[:5]
    _run(db, a, found=40, saved=6, outcome="success_with_results")
    _run(db, b, found=473, saved=0, duplicates=470, skipped_expired=3,
         outcome="success_no_new")
    _run(db, c, found=0, saved=0, outcome="confirmed_empty")
    _run(db, d, status="failed", outcome="blocked",
         error_message="A page came back, but it is a bot check")
    _run(db, e, status="failed", outcome="no_fetch", minutes=5)
    _run(db, e, found=12, saved=0, outcome="success_no_new",
         started_at=START - timedelta(days=2))              # older night: ignored
    s = nss.build(db, since=START)
    assert s["total"] == len(SCRAPER_REGISTRY)
    assert sum(s["counts"].values()) == s["total"]
    c_ = s["counts"]
    assert (c_["new_leads"], c_["no_new"], c_["empty"], c_["failed"]) == (1, 1, 1, 2)
    assert s["scraped"] == 5 and s["yielding"] == 2 and s["nothing"] == 3
    assert s["groups"]["no_new"][0]["detail"].startswith("473 found: 470 already stored, 3 closed")
    failed = {r["key"]: r["detail"] for r in s["groups"]["failed"]}
    assert failed[d].startswith("blocked by the site")


def test_sources_not_in_the_run_say_why(db):
    a = _keys()[0]
    db.add(DirectoryEntry(kind="website", key=a, name=a, scope=a, status="dropped"))
    db.commit()
    s = nss.build(db, since=START)
    why = {r["key"]: r["detail"] for r in s["groups"]["not_scraped"]}
    assert why[a] == "dropped in Directories"
    assert why["devex"].startswith("held out of production")
    assert any(v.startswith("did not run") for v in why.values())


def test_text_and_html_name_every_group_and_source(db):
    a, b = _keys()[:2]
    _run(db, a, found=5, saved=2, outcome="success_with_results")
    _run(db, b, status="failed", outcome="parse_zero")
    s = nss.build(db, since=START)
    text = nss.render_text(s)
    assert f"Sources on the platform: {len(SCRAPER_REGISTRY)}" in text
    assert "Found new leads (1):" in text and "Failed: could not read the site (1):" in text
    assert "Giving results: 1 of 2 scraped sources" in text
    html = nss.render_html(s, ["Nightly scrape is not currently running."])
    name = SCRAPER_REGISTRY[a].display_name
    assert "<table" in html and name.replace("&", "&amp;") in html


def test_morning_email_carries_the_full_source_list(db, monkeypatch):
    from contextlib import contextmanager

    from app.database import db as db_mod
    from app.services import email_service
    from app.services import scheduler as mod

    a = _keys()[0]
    _run(db, a, found=5, saved=2, outcome="success_with_results")

    @contextmanager
    def scope():
        yield db
    monkeypatch.setattr(db_mod, "session_scope", scope)
    sent = []
    monkeypatch.setattr(email_service, "send_alert",
                        lambda subject, body, to=None, html=None: sent.append((body, html)))
    report = {"state": "idle", "elapsed_min": 136, "idle_min": 0, "statuses": {},
              "total": 1, "saved": 2, "running": [], "problems": []}
    mod._alert("Nightly scrape report: success", "Nightly scrape is not currently running.",
               report, START, True)
    body, html = sent[0]
    assert "Run duration: 136 min." in body
    assert f"Sources on the platform: {len(SCRAPER_REGISTRY)}" in body
    assert html and "Found new leads (1)" in html
