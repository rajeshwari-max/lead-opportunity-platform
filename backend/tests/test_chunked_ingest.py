"""Big single-page sources (UNDP, UNGM) are stored in chunks, each counting as
progress, so the 30-minute stall check does not end them while storing."""
from __future__ import annotations

import asyncio

from app.services import scraper_manager as mod
from app.services.scraper_manager import ScraperManager


class _OnePage:
    name = "one_page"
    display_name = "One page"
    curated = True
    requires_js = False
    stale_page_streak_override = 0
    last_probe: dict = {}

    def __init__(self, rows):
        self.rows = rows

    async def crawl(self, stop, pause, progress):
        await progress("page_start", {"page": 1})
        yield self.rows
        await progress("page_done", {"page": 1, "found": len(self.rows)})


def test_a_big_page_is_stored_in_chunks_and_counts_add_up(monkeypatch):
    monkeypatch.setattr(mod.settings, "ingest_chunk_rows", 50)
    manager = ScraperManager()
    calls: list[int] = []

    def fake_ingest(batch, curated, source_key):
        calls.append(len(batch))
        return (len(batch), len(batch), 0, 0, 0, 0)

    monkeypatch.setattr(manager, "_ingest", fake_ingest)
    monkeypatch.setattr(manager, "_open_run", lambda *a: 1)
    monkeypatch.setattr(manager, "_close_run", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(manager, "_last_good_signature", lambda *a: "")
    scraper = _OnePage(list(range(120)))
    manager.progress = {scraper.name: {"display_name": scraper.display_name, "pages": 0,
                                       "found": 0, "saved": 0, "new_live": 0,
                                       "skipped_expired": 0, "duplicates": 0,
                                       "off_vertical": 0, "spam": 0, "errors": 0,
                                       "status": "queued"}}
    manager.source_activity = {}
    try:
        asyncio.run(manager._run_source(scraper))
    except Exception:
        pass        # run bookkeeping after the crawl is not under test here
    assert calls == [50, 50, 20]
    assert manager.progress[scraper.name]["saved"] == 120
    assert manager.progress[scraper.name]["found"] == 120
