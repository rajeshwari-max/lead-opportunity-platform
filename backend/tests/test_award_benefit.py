"""Award leads say whether they give money, a trophy / recognition, or both."""
from datetime import datetime

from app.database.models import Category, Status
from app.schemas.opportunity import OpportunityOut
from app.services.award_benefit import detect


def test_detects_money_trophy_both_and_neither():
    assert detect("Winners receive a cash prize of USD 10,000 and a trophy")["type"] == "both"
    assert detect("The award carries Rs 5 lakh")["type"] == "monetary"
    assert detect("Prize money: €25,000")["type"] == "monetary"
    assert detect("Gold medal and a certificate of excellence")["type"] == "recognition"
    assert detect("Nominations open for the leadership award")["type"] == "unknown"


def test_people_counts_are_not_mistaken_for_money():
    assert detect("Programmes that reached 2 million people across India")["type"] == "unknown"


def test_amount_field_counts_as_money_and_evidence_is_kept():
    found = detect("Leadership award", funding_amount="USD 5,000")
    assert found == {"type": "monetary", "evidence": "Amount: USD 5,000"}
    assert "trophy" in detect("Each winner gets a trophy at the ceremony")["evidence"]


def _out(category, summary):
    return OpportunityOut(
        id=1, unique_id="u", title="Example award", organization="Org", country="", region="",
        funding_type="", vertical="", category=category, deadline=None, website="",
        opportunity_url="", summary=summary, location="", eligibility="", funding_amount="",
        status=Status.ACTIVE, source_website="Src", date_scraped=datetime(2026, 11, 30))


def test_api_rows_carry_the_award_benefit_only_for_awards():
    award = _out(Category.AWARD, "A trophy and prize money of INR 1,00,000")
    assert (award.award_benefit, award.award_benefit_source) == ("both", "detected")
    assert _out(Category.GRANT, "A trophy and INR 1,00,000").award_benefit is None


# ------------------------------------------------------------ scraping awards

import pytest                                                           # noqa: E402

from app.schemas.opportunity import RawOpportunity                     # noqa: E402
from app.services.award_benefit import dashboard_categories, is_award_call, keep_award  # noqa: E402


def test_which_titles_are_award_calls():
    assert is_award_call("Young Innovator Award 2027: nominations open")
    assert is_award_call("Global Water Prize")
    assert not is_award_call("Contract Award: Supply of laptops")
    assert not is_award_call("Small Grants Award Programme")              # a grant call
    assert not is_award_call("Call for Proposals: Climate Award Fund")


def test_only_awards_with_money_are_kept():
    assert keep_award("Innovator Award", "Winners receive USD 20,000")
    assert keep_award("Innovator Award", "A trophy and a cash prize")
    assert keep_award("Innovator Award", "The award includes a grant to scale the project")
    assert not keep_award("Innovator Award", "Winners receive a trophy and a certificate")
    assert not keep_award("Innovator Award", "Nominate a leader you admire")


def test_award_is_a_dashboard_category_only_when_switched_on(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "award_category_enabled", True)
    assert "Award" in dashboard_categories()
    monkeypatch.setattr(settings, "award_category_enabled", False)
    assert "Award" not in dashboard_categories()


def _raw(title, summary, url):
    return RawOpportunity(title=title, organization="Example Foundation", summary=summary,
                          source_website="Example Awards", website="https://example.org",
                          opportunity_url=url, deadline_raw="31 December 2027")


@pytest.fixture()
def db_mod(monkeypatch):
    import importlib
    import os
    import tempfile
    monkeypatch.setenv("LOP_DATABASE_URL", f"sqlite:///{os.path.join(tempfile.mkdtemp(), 'awards.db')}")
    from app.core import config as config_mod
    importlib.reload(config_mod)
    monkeypatch.setattr(config_mod.settings, "semantic_mode", "off")
    monkeypatch.setattr(config_mod.settings, "english_only", False)
    from app.database import db as db_module
    importlib.reload(db_module)
    db_module.init_db()
    return db_module


def test_scraping_keeps_money_awards_and_drops_trophy_awards(db_mod):
    from sqlalchemy import select

    from app.database.models import Category, Opportunity
    from app.services.scraper_manager import ScraperManager
    manager = ScraperManager()
    manager._ingest([
        _raw("Young Innovator Award 2027", "Applications open. Winners receive USD 25,000.",
             "https://example.org/awards/innovator"),
        _raw("Community Leadership Award 2027", "Nominations open. Winners receive a trophy and certificate.",
             "https://example.org/awards/leadership"),
    ], source_key="example_awards")
    with db_mod.session_scope() as db:
        rows = {o.opportunity_url.rsplit("/", 1)[1]: o for o in db.scalars(select(Opportunity))}
    assert "innovator" in rows, manager.__dict__.get("_reject_reasons")
    assert rows["innovator"].category == Category.AWARD
    assert "leadership" not in rows


def test_open_award_calls_are_not_mistaken_for_past_winners():
    from app.services.opportunity_gate import is_already_awarded
    assert not is_already_awarded("Young Innovator Award 2027", "Winners receive USD 25,000.")
    assert is_already_awarded("Winners of the 2025 Innovator Award", "")
    assert is_already_awarded("Example NGO won the Water Prize", "")


def test_existing_award_leads_are_split_by_money(tmp_path):
    import importlib.util
    from datetime import date, timedelta

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.database.models import Base, Category, Opportunity, Status
    spec = importlib.util.spec_from_file_location(
        "award_money_check", __file__.replace("tests/test_award_benefit.py", "scripts/award_money_check.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    engine = create_engine(f"sqlite:///{tmp_path / 'a.db'}")
    Base.metadata.create_all(engine)
    soon = date.today() + timedelta(days=30)
    common = dict(organization="Org", status=Status.ACTIVE, deadline=soon, deadline_state="dated")
    with Session(engine) as db:
        db.add_all([
            Opportunity(unique_id="1", title="Innovator Award", summary="Prize money USD 5,000",
                        category=Category.AWARD, source_website="Src", **common),
            Opportunity(unique_id="2", title="Leadership Award", summary="A trophy and certificate",
                        category=Category.AWARD, source_website="Src", **common),
            Opportunity(unique_id="3", title="Excellence Award", summary="Nominate a colleague",
                        category=Category.GRANT, source_website="Src", **common),
            Opportunity(unique_id="4", title="Hand-entered Award", summary="Trophy",
                        category=Category.AWARD, source_website="Manual entry", **common),
            Opportunity(unique_id="5", title="Water grant", summary="USD 10,000",
                        category=Category.GRANT, source_website="Src", **common),
        ])
        db.commit()
        keeps, archive = mod.split(db)
    assert sorted(o.title for o, _ in keeps) == ["Hand-entered Award", "Innovator Award"]
    assert sorted(o.title for o, _ in archive) == ["Excellence Award", "Leadership Award"]
