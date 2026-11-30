"""Filtering Engine — all filtering happens in SQL (never re-scrapes).

Free-text search uses SQLite FTS5 (instant across 100k rows) with a LIKE
fallback if the FTS table is unavailable.
"""
from __future__ import annotations

from datetime import date
from math import ceil

from sqlalchemy import Select, case, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import Category, Opportunity, ScrapeRun, Status
from app.schemas.opportunity import (
    OpportunityFilters,
    OpportunityOut,
    PaginatedOpportunities,
    StatsOut,
)
from app.services.actionable import (
    actionable_clause,
    new_leads_window_utc,
    application_today,
    expired_clause,
    strict_actionable_clause,
)
from app.services.verticals import VERTICALS
from app.services.brand_keywords import BRANDS

_SORTABLE = {
    "deadline": Opportunity.deadline,
    "title": Opportunity.title,
    "organization": Opportunity.organization,
    "category": Opportunity.category,
    "date_scraped": Opportunity.date_scraped,
    "source_website": Opportunity.source_website,
}



def _dashboard_categories() -> list[str]:
    from app.services.award_benefit import dashboard_categories
    return dashboard_categories()


class FilterService:
    """Stateless query builder; injected with a per-request Session."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # --------------------------------------------------------------- queries
    def query(self, f: OpportunityFilters) -> PaginatedOpportunities:
        stmt = self._base_statement(f)
        total = self.db.execute(
            select(func.count()).select_from(stmt.subquery())
        ).scalar_one()

        sort_col = _SORTABLE.get(f.sort_by, Opportunity.deadline)
        order = sort_col.desc() if f.sort_dir == "desc" else sort_col.asc()
        # `id` is the tiebreaker, and it is not optional. Every sortable column
        # here is heavily non-unique — 9,261 live rows share a few hundred
        # deadline values, and 6,222 have no deadline at all — so ORDER BY
        # deadline alone leaves the order of tied rows undefined. SQLite is then
        # free to order them differently between the query for page 2 and the
        # query for page 3, and OFFSET slices whatever order it produced: rows
        # get shown twice and others are never shown at all. That is invisible
        # from any single page, which is why paging felt lossy.
        stmt = stmt.order_by(order.nullslast(),   # ongoing (no deadline) after dated ones
                             Opportunity.id.asc())

        page_size = max(1, min(f.page_size, 200))
        page = max(1, f.page)
        rows = self.db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).scalars().all()

        return PaginatedOpportunities(
            items=[OpportunityOut.model_validate(r) for r in rows],
            total=total, page=page, page_size=page_size,
            pages=max(1, ceil(total / page_size)),
        )

    def rows_for_export(self, f: OpportunityFilters) -> list[Opportunity]:
        stmt = self._base_statement(f).order_by(Opportunity.deadline.asc())
        return list(self.db.execute(stmt).scalars().all())

    def _base_statement(self, f: OpportunityFilters) -> Select:
        live_clause = (
            actionable_clause()
            if getattr(f, "include_undated", False)
            else strict_actionable_clause()
        )
        if getattr(f, "approved", False):
            # The approved set used to skip the deadline predicate entirely.
            # The reasoning was that a curated hand-off should not "silently
            # empty itself" as deadlines pass — which is a real concern, and the
            # wrong fix. What it produced was the one view in the product that
            # showed closed calls as current, and it is where the 1,481 ACTIVE
            # rows with a passed deadline were visible.
            #
            # A row leaving the working view is not data loss: nothing is
            # deleted, and `include_expired` brings the full history straight
            # back. The default answers "what can we still respond to", which is
            # what someone opening a working view is asking.
            stmt = select(Opportunity).where(Opportunity.approved.is_(True))
            if not getattr(f, "include_expired", False):
                stmt = stmt.where(live_clause)
        elif getattr(f, "archived", False):
            # Explicit opt-in to the historical archive. It holds tens of
            # thousands of closed calls, so it stays out of the default view and
            # out of the stat cards unless asked for.
            stmt = select(Opportunity).where(Opportunity.status == Status.EXPIRED)
        else:
            # One definition, in services/actionable.py, rather than a copy
            # here and another in matching_service. The old inline version read
            # `deadline IS NULL` as "ongoing", which also swept up every row
            # whose date simply could not be parsed.
            stmt = select(Opportunity).where(live_clause)
        stmt = stmt.where(Opportunity.unique_id.not_like("merged:%"))
        # The working dashboard is intentionally scoped to the opportunity
        # types the team acts on.  Old rows labelled Other/Award/Challenge used
        # to leak into the table even though the filter cards and charts hid
        # those categories.  Enforce the same allow-list at the query boundary
        # so counts, pagination and exports all agree.
        if f.opportunity_types_only:
            from app.services.award_benefit import dashboard_categories
            enabled_categories = [
                Category(value) for value in dashboard_categories()
                if value in Category._value2member_map_
            ]
            if enabled_categories:
                stmt = stmt.where(Opportunity.category.in_(enabled_categories))
            # New ingestion refuses these already.  This clause protects the
            # dashboard from legacy rows that pre-date direct-link validation.
            stmt = stmt.where(
                Opportunity.opportunity_url.is_not(None),
                Opportunity.opportunity_url != "",
            )
        if getattr(f, "new_today", False):
            # Matches the "New Today" stat card. Clicking it used to only change
            # the sort order, so the table looked identical and the card seemed
            # broken; it now narrows to exactly what the card counted.
            day_start, day_end = new_leads_window_utc()
            stmt = stmt.where(
                Opportunity.date_scraped >= day_start,
                Opportunity.date_scraped < day_end,
            )
        if getattr(f, "work_type", ""):
            stmt = stmt.where(Opportunity.work_type == f.work_type)
        if getattr(f, "study_type", ""):
            stmt = stmt.where(Opportunity.study_type == f.study_type)
        # English-only and classified-only DEFAULT to on, and are now actually
        # options again.
        #
        # They were `if True:` — the flags existed on the filter model, were
        # documented as options, and were ignored. That is a dishonest API
        # contract whatever the behaviour behind it: a caller passing
        # has_vertical=false got the same rows as one passing true, silently.
        #
        # It also made the Unclassified section impossible. Those rows are
        # excluded from the working table on purpose, and the section that
        # exists to review them has to be able to ask for them.
        #
        # The defaults are unchanged, so no existing view moves: the team works
        # in English and routes work by vertical, and a row that is neither
        # readable nor ownable is noise in the main table.
        if f.english_only:
            for lo, hi in (("\u0590", "\u05ff"), ("\u0600", "\u06ff"),
                           ("\u0400", "\u04ff"), ("\u0900", "\u097f"),
                           ("\u0e00", "\u0e7f"), ("\u4e00", "\u9fff"),
                           ("\u3040", "\u30ff"), ("\uac00", "\ud7af")):
                stmt = stmt.where(~Opportunity.title.op("GLOB")(f"*[{lo}-{hi}]*"))
        if f.unclassified_only:
            # Reading unclassified listings uses the ordinary authenticated
            # opportunity API. Human decisions and admin review remain separate.
            from app.services.verticals import HUMAN
            stmt = stmt.where(
                or_(Opportunity.verticals.is_(None), Opportunity.verticals == ""),
                or_(Opportunity.brands.is_(None), Opportunity.brands == ""),
                or_(Opportunity.archetypes.is_(None),
                    ~Opportunity.archetypes.like("%Social Business%")),
                or_(Opportunity.verticals_source.is_(None), Opportunity.verticals_source != HUMAN),
            )
        elif f.has_vertical and not f.brands:
            # A non-CMS brand is an ownership label in its own right. Requiring
            # a Devsol vertical as well would hide correctly matched Vrutti,
            # Swasti, Green Foundation or Upfront opportunities merely because
            # they sit outside the CMS taxonomy.
            stmt = stmt.where(or_(
                Opportunity.verticals.is_not(None) & (Opportunity.verticals != ""),
                # Devsol by itself is only a parent bucket; without one of its
                # six verticals it has no usable classification. Social
                # Business is a complete CMS archetype and is routable alone.
                Opportunity.archetypes.like("%Social Business%"),
                Opportunity.brands.is_not(None) & (Opportunity.brands != ""),
            ))
        if f.categories:
            stmt = stmt.where(Opportunity.category.in_([Category(c) for c in f.categories]))
        ownership_clauses = []
        if f.verticals and not f.unclassified_only:
            ownership_clauses.append(self._vertical_clause(f.verticals))
        if f.brands:
            ownership_clauses.append(self._brand_clause(f.brands))
        if ownership_clauses:
            # These controls are branches of one Brands tree. Selecting Health
            # and Swasti means either ownership path, not only opportunities
            # that happen to match both.
            stmt = stmt.where(or_(*ownership_clauses))
        if f.countries:
            stmt = stmt.where(Opportunity.country.in_(f.countries))
        if f.regions:
            stmt = stmt.where(Opportunity.region.in_(f.regions))
        if f.sources:
            stmt = stmt.where(Opportunity.source_website.in_(f.sources))
        if f.organizations:
            stmt = stmt.where(Opportunity.organization.in_(f.organizations))
        if f.deadline_after:
            stmt = stmt.where(Opportunity.deadline >= f.deadline_after)
        if f.deadline_before:
            stmt = stmt.where(Opportunity.deadline <= f.deadline_before)
        if f.search.strip():
            stmt = stmt.where(Opportunity.id.in_(self._search_ids(f.search.strip())))
        return stmt

    @staticmethod
    def _vertical_clause(selected: list[str]):
        """Match any selected canonical vertical.

        `verticals` is comma-separated multi-label ("Health, Climate/Sustainability"),
        so membership is a LIKE test; the legacy free-text `vertical` column is
        matched too for pre-classification rows. OR across selections =
        multi-select union, as the sidebar implies.
        """
        clauses = []
        for s in selected:
            clauses.append(Opportunity.verticals.like(f"%{s}%"))
            clauses.append(func.lower(Opportunity.vertical) == s.lower())
        return or_(*clauses)

    @staticmethod
    def _brand_clause(selected: list[str]):
        """Match a brand, including CMS's separate archetype/vertical storage."""
        valid = [brand for brand in selected if brand == "CMS" or brand in BRANDS]
        clauses = []
        for brand in valid:
            if brand == "CMS":
                # CMS is the parent of Devsol and Social Business, not a value
                # written to the non-CMS `brands` column by the classifier.
                # Keep older rows with canonical verticals discoverable too.
                clauses.append(or_(
                    Opportunity.archetypes.like("%Social Business%"),
                    *(Opportunity.verticals.like(f"%{vertical}%") for vertical in VERTICALS),
                ))
                continue
            # Delimiters prevent a future brand name from matching merely
            # because it is a substring of another one.
            clauses.extend([
                Opportunity.brands == brand,
                Opportunity.brands.like(f"{brand}, %"),
                Opportunity.brands.like(f"%, {brand}"),
                Opportunity.brands.like(f"%, {brand}, %"),
            ])
        return or_(*clauses) if clauses else text("0 = 1")

    def _search_ids(self, query: str) -> Select | list[int]:
        """FTS5 prefix search ('health' → health*), LIKE fallback."""
        try:
            fts_query = " ".join(f'"{tok}"*' for tok in query.split()[:6])
            rows = self.db.execute(
                text("SELECT rowid FROM opportunities_fts WHERE opportunities_fts MATCH :q"),
                {"q": fts_query},
            ).scalars().all()
            return list(rows)
        except Exception:
            like = f"%{query}%"
            return select(Opportunity.id).where(
                Opportunity.title.ilike(like)
                | Opportunity.organization.ilike(like)
                | Opportunity.summary.ilike(like)
                | Opportunity.vertical.ilike(like)
            )

    # ---------------------------------------------------------------- facets
    def facets(self, f: OpportunityFilters | None = None) -> dict[str, list[str]]:
        """Distinct values powering the filter sidebar (normalized across sources).

        Every step is defensive about NULLs and non-strings. This endpoint feeds
        the entire filter sidebar, so when it raises, the sidebar renders nothing
        at all — the user sees an app with no filters and no error, which is a
        very expensive way to signal one bad row. Rows imported from another
        database can carry NULL in columns the ORM treats as always-string
        (SQLAlchemy defaults apply on insert through the ORM, not at the DB
        level), and `NULL != ''` is NULL in SQL, so such rows slip past the
        obvious guard.
        """
        f = f or OpportunityFilters()

        # Each facet is computed against every OTHER active filter, but not its
        # own. Applying its own filter too would collapse the list to whatever
        # is already picked — choose one source and the source dropdown would
        # offer only that source, leaving no way to add a second or see what
        # else exists. Excluding it is what makes the control still usable
        # after a selection.
        #
        # Statements are cached by the excluded field, because when only one
        # filter is active the other facets all share the same statement and
        # would otherwise repeat an identical scan five times.
        stmt_cache: dict[str, object] = {}

        def scoped(exclude: str):
            if exclude not in stmt_cache:
                narrowed = f.model_copy(update={exclude: []}) if getattr(f, exclude, None) else f
                stmt_cache[exclude] = self._base_statement(narrowed).subquery()
            return stmt_cache[exclude]

        def distinct(col_name: str, exclude: str) -> list[str]:
            col = scoped(exclude).c[col_name]
            rows = self.db.execute(
                select(col).where(col.is_not(None)).where(col != "").distinct()
            ).scalars().all()
            # `category` comes back as the Category enum, whose str() is
            # "Category.GRANT" — unwrap it to the value the UI filters on
            # ("Grant"), or the category list silently comes back empty.
            out = set()
            for r in rows:
                if r is None:
                    continue
                v = r.value if hasattr(r, "value") else str(r)
                if v.strip():
                    out.add(v)
            return sorted(out)

        def narrowed_or_all(col_name: str, exclude: str) -> list[str]:
            """Narrowed values, falling back to the full list when empty.

            A narrowed facet that comes back empty removes the whole section
            from the sidebar, and the user sees filters "disappearing" — which
            is what happens the moment you pick a source whose rows carry no
            country at all (UNDP Procurement and World Bank both do, because
            their detail pages aren't scraped yet). A control that vanishes
            reads as a broken app; showing every value is worse only in that
            some choices return nothing, which is visible and recoverable.
            """
            values = distinct(col_name, exclude)
            if values:
                return values
            return distinct_unfiltered(col_name)

        def distinct_unfiltered(col_name: str) -> list[str]:
            col = getattr(Opportunity, col_name)
            rows = self.db.execute(
                select(col).where(col.is_not(None)).where(col != "").distinct()
            ).scalars().all()
            out = set()
            for r in rows:
                v = r.value if hasattr(r, "value") else str(r)
                if v and v.strip():
                    out.add(v)
            return sorted(out)

        def keep_selected(values: list[str], chosen: list[str]) -> list[str]:
            """Never hide something the user has currently ticked.

            A narrowed list can otherwise strand a selection: pick source X,
            then filter to a vertical X has no rows in, and X disappears from
            the dropdown while still filtering the table — an empty result with
            no visible control to undo it.
            """
            return sorted(set(values) | {c for c in (chosen or []) if c})

        present_sources = set(distinct("source_website", "sources"))
        present_categories = set(distinct("category", "categories"))
        present_verticals = " | ".join(distinct("verticals", "verticals"))

        return {
            # Fixed taxonomies keep their canonical order rather than being
            # re-sorted alphabetically by whatever the data happens to contain.
            "categories": [
                c.value for c in Category
                if c.value in _dashboard_categories()
                and (not present_categories
                     or c.value in present_categories
                     or c.value in (f.categories or []))
            ],
            # The six verticals are a fixed taxonomy and always shown. Hiding
            # one because the current selection has no rows in it removes the
            # only control that could widen the selection again.
            "verticals": list(VERTICALS),
            "brands": ["CMS", *BRANDS],
            "countries": keep_selected(narrowed_or_all("country", "countries"), f.countries),
            "regions": keep_selected(narrowed_or_all("region", "regions"), f.regions),
            # Only sources that actually have a row in the current view. The
            # registry baseline is deliberately not merged in here any more: it
            # listed all 86 configured scrapers regardless of whether any of
            # them had produced a single matching row, which is precisely the
            # noise this is meant to remove.
            "sources": keep_selected(sorted(present_sources), f.sources),
            "organizations": distinct("organization", "organizations")[:500],
        }

    # ----------------------------------------------------------------- stats
    def stats(self, f: OpportunityFilters | None = None) -> StatsOut:
        """Dashboard statistics. When filters are passed (vertical, category,
        search, …) every number/chart/deadline reflects the filtered subset —
        with no filters the behaviour is identical to before."""
        f = f or OpportunityFilters()
        # Stats ignore pagination/sort but honour every data filter.
        active = self._base_statement(f).subquery()

        def group_count(col_name: str) -> dict[str, int]:
            col = active.c[col_name]
            rows = self.db.execute(
                select(col, func.count()).where(col != "").group_by(col)
                .order_by(func.count().desc()).limit(12)
            ).all()
            return {(k.value if hasattr(k, "value") else str(k)): v for k, v in rows}

        day_start, day_end = new_leads_window_utc()
        brand_names = (
            "Green Foundation", "Vrutti", "Swasti", "Setu", "Upfront",
            "Community Action Collab",
        )
        cms_condition = or_(
            active.c.archetypes.like("%Social Business%"),
            *(active.c.verticals.like(f"%{v}%") for v in VERTICALS),
        )
        delimited_brands = (
            "," + func.replace(func.coalesce(active.c.brands, ""), ", ", ",") + ","
        )
        # One aggregate scan replaces 16 full scans (six verticals, seven
        # brands, total and today). On SQLite those scans ran serially on every
        # filter change and were the main cause of lead-dashboard slowdown.
        aggregate_columns = [
            func.count().label("total"),
            func.sum(case((
                (active.c.date_scraped >= day_start)
                & (active.c.date_scraped < day_end), 1), else_=0)).label("today"),
            *[
                func.sum(case((active.c.verticals.like(f"%{name}%"), 1), else_=0))
                .label(f"vertical_{index}")
                for index, name in enumerate(VERTICALS)
            ],
            func.sum(case((cms_condition, 1), else_=0)).label("brand_cms"),
            *[
                func.sum(case((delimited_brands.like(f"%,{name},%"), 1), else_=0))
                .label(f"brand_{index}")
                for index, name in enumerate(brand_names)
            ],
        ]
        metrics = self.db.execute(
            select(*aggregate_columns).select_from(active)
        ).one()._mapping
        total = int(metrics["total"] or 0)
        todays = int(metrics["today"] or 0)
        vertical_counts = {
            name: int(metrics[f"vertical_{index}"] or 0)
            for index, name in enumerate(VERTICALS)
            if metrics[f"vertical_{index}"]
        }
        brand_counts = {"CMS": int(metrics["brand_cms"] or 0)}
        brand_counts.update({
            name: int(metrics[f"brand_{index}"] or 0)
            for index, name in enumerate(brand_names)
        })
        upcoming_ids = select(active.c.id).where(
            active.c.deadline >= application_today()
        )
        upcoming = self.db.execute(
            select(Opportunity)
            .where(Opportunity.id.in_(upcoming_ids))
            .order_by(Opportunity.deadline.asc()).limit(8)   # dated only — ongoing has no urgency
        ).scalars().all()
        last = self.db.execute(
            select(func.max(ScrapeRun.finished_at))
        ).scalar_one_or_none()

        return StatsOut(
            total_active=total,
            # Only enabled categories surface in cards/charts (hides Challenge/Other)
            by_category={
                k: v for k, v in group_count("category").items()
                if k in _dashboard_categories()
            },
            by_region=group_count("region"),
            by_vertical=vertical_counts,
            by_brand=brand_counts,
            todays_new=todays,
            upcoming_deadlines=[OpportunityOut.model_validate(o) for o in upcoming],
            last_scraped=last,
        )
