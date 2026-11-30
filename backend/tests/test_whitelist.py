"""Leads from a whitelisted organisation are flagged with its name."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.models import Base, DirectoryEntry
from app.services.whitelist import apply_flags, match, whitelist


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'w.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([
            DirectoryEntry(kind="organisation", key="1", name="UNDP", role="whitelist",
                           institution="United Nations Development Programme", status="active"),
            DirectoryEntry(kind="organisation", key="2", name="EC", role="whitelist", status="active"),
            DirectoryEntry(kind="organisation", key="3", name="Gates Foundation", role="whitelist",
                           status="paused"),
            DirectoryEntry(kind="organisation", key="4", name="Partner NGO", role="resource",
                           status="active"),
        ])
        session.commit()
        yield session


def test_whole_word_and_other_names_match(db):
    entries = whitelist(db)
    assert match(entries, "UNDP Procurement") == "UNDP"
    assert match(entries, "United Nations Development Programme (UNDP)") == "UNDP"
    assert match(entries, "", "UNDP Procurement Notices") == "UNDP"        # source website
    assert match(entries, "UNDPX Ltd") is None


def test_short_names_only_match_exactly(db):
    entries = whitelist(db)
    assert match(entries, "EC") == "EC"
    assert match(entries, "EC Foundation") is None


def test_only_active_whitelist_entries_count(db):
    entries = whitelist(db)
    assert match(entries, "Bill & Melinda Gates Foundation") is None        # paused
    assert match(entries, "Partner NGO") is None                            # resource, not whitelist


def test_api_rows_get_the_flag(db):
    rows = [SimpleNamespace(organization="UNDP Procurement", source_website="UNDP", whitelisted_by=None),
            SimpleNamespace(organization="World Bank", source_website="World Bank", whitelisted_by=None)]
    apply_flags(db, rows)
    assert [r.whitelisted_by for r in rows] == ["UNDP", None]
