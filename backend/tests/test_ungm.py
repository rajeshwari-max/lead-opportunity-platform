"""UNGM public notice list (scrapers/ungm.py)."""
from __future__ import annotations

from pathlib import Path

import app.scrapers  # noqa: F401
from app.scrapers.registry import SCRAPER_REGISTRY

FIXTURE = Path(__file__).parent / "fixtures" / "ungm_notices.html"


def _items():
    s = SCRAPER_REGISTRY["ungm"]()
    return s.parse_listing(FIXTURE.read_text(encoding="utf-8"), s.start_url)


def test_every_notice_row_is_read_and_the_header_is_not():
    items = _items()
    assert len(items) == 4
    assert items[0].title == ("RFP/CRVS/2610/64 Design,Configuration,Deployment, "
                              "& Rollout of OneRegistry CRVS")


def test_fields_come_from_their_own_cells():
    rfp = next(i for i in _items() if "Parametric Insurance" in i.title)
    assert rfp.deadline_raw == "30-Nov-2026"
    assert rfp.organization == "UNDP" and rfp.country == "India"
    assert rfp.opportunity_url == "https://www.ungm.org/Public/Notice/322569"
    assert rfp.record_type == "rfp" and rfp.category_hint.value == "RFP"
    assert "UNDP-IND-00861" in rfp.summary and "Published 13-Nov-2026" in rfp.summary


def test_notice_types_map_to_record_types():
    by_title = {i.title[:20]: i.record_type for i in _items()}
    assert by_title["381-Senior Utility S"] == "consultancy"
    assert by_title["Provision of TOGAF E"] == "eoi"


def test_ungm_is_registered_with_a_contract_and_is_curated():
    from app.services.source_manifest import contract_for
    cls = SCRAPER_REGISTRY["ungm"]
    assert cls.curated and not cls.enrich_details
    c = contract_for("ungm")
    assert c.production_enabled and c.scope_status.value == "confirmed"


# --- the browser step: partial lists are kept, scrolling is time-limited -----

class _FakePage:
    def __init__(self, fail_after=None):
        self.rows = 15
        self.scrolls = 0
        self.fail_after = fail_after
        self.mouse = self

    def goto(self, url, **kw):
        self.goto_kw = kw

    def wait_for_selector(self, sel, timeout):
        pass

    def locator(self, sel):
        page = self

        class _L:
            def count(self):
                return page.rows
        return _L()

    def wheel(self, x, y):
        self.scrolls += 1
        if self.fail_after is not None and self.scrolls > self.fail_after:
            raise RuntimeError("Target crashed")

    def evaluate(self, js):
        pass

    def wait_for_function(self, js, timeout):
        self.rows += 15

    def content(self):
        return f"<html>{self.rows} rows</html>"


def _run_fetch(monkeypatch, page):
    import contextlib
    import sys
    import types

    class _Browser:
        def new_context(self, **kw):
            return types.SimpleNamespace(new_page=lambda: page)

        def close(self):
            pass

    pw = types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **kw: _Browser()))
    fake = types.ModuleType("playwright.sync_api")
    fake.sync_playwright = lambda: contextlib.nullcontext(pw)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake)
    return SCRAPER_REGISTRY["ungm"]()._fetch_rendered_sync("https://www.ungm.org/Public/Notice")


def test_a_failure_part_way_down_keeps_the_notices_already_loaded(monkeypatch):
    html = _run_fetch(monkeypatch, _FakePage(fail_after=4))
    assert html == "<html>75 rows</html>"


def test_scrolling_stops_at_the_time_limit(monkeypatch):
    from app.scrapers import ungm
    monkeypatch.setattr(ungm.settings, "ungm_scroll_minutes", 1)
    monkeypatch.setattr(ungm.settings, "ungm_max_notices", 3000)
    clock = iter(range(0, 10_000, 20))          # 20 s per tick
    monkeypatch.setattr(ungm.time, "monotonic", lambda: next(clock))
    page = _FakePage()
    html = _run_fetch(monkeypatch, page)
    assert page.scrolls < 5                     # stopped after ~60 s, not at the cap
    assert html.startswith("<html>")


def test_page_open_waits_for_the_document_not_every_tracker(monkeypatch):
    page = _FakePage(fail_after=0)
    _run_fetch(monkeypatch, page)
    assert page.goto_kw["wait_until"] == "domcontentloaded"
    assert page.goto_kw["timeout"] >= 90_000
