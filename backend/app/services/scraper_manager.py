"""ScraperManager — orchestrates concurrent scrape jobs with pause/resume/stop,
live logs, progress %, ETA, and the normalize→filter→classify→dedupe→save pipeline.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import Counter, deque
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select, update, text

from app.core.config import settings
from app.database.db import immediate_session_scope, session_scope
from app.database.models import Category, Opportunity, ScrapeRun, Status
from app.services import run_lock
from app.services.scrape_outcome import Evidence, Outcome, classify
from app.schemas.opportunity import RawOpportunity
from app.scrapers.base_scraper import BaseScraper
from app.scrapers.registry import get_scrapers
from app.services.classification import (
    Classifier,
    KeywordClassifier,
    category_hint_for_record_type,
)
from app.services.brands import brands_to_str
from app.services.ml_hierarchy import classify_hierarchy
from app.services.deadline_parser import DeadlineParser
from app.services.deduplication import make_unique_id
from app.services.amounts import clean_amount, extract_amount
from app.services.geography import normalize_geo
from app.services.links import canonical_link, is_usable_link
from app.services.actionable import (
    DeadlineState,
    classify_deadline,
)
from app.services.opportunity_gate import is_opportunity
from app.services.source_manifest import (
    contract_for,
    disabled_sources,
    record_is_in_scope,
)
from app.services.deadline_audit import is_sentinel
from app.services.site_chrome import is_site_chrome_document
from app.services.spam import is_spam
from app.services import english_only
from app.services.organization import extract_organization, tidy_organization
from app.services.verticals import HUMAN as HUMAN_VERTICALS_SOURCE
from app.services.verticals import VERTICALS as ALL_VERTICALS
from app.services.verticals import VERTICAL_SOCIAL_BUSINESS, verticals_to_str
from app.services.study_type import classify_study_type
from app.services.work_type import classify_work_type

log = logging.getLogger("scraper")


class ScraperManager:
    """Singleton coordinating one scrape job at a time (parallel across sources).

    Dependency-injected engines make each stage swappable (e.g. an ML classifier)
    without touching orchestration code.
    """

    def __init__(
        self,
        classifier: Classifier | None = None,
        deadline_parser: DeadlineParser | None = None,
    ) -> None:
        self.classifier = classifier or KeywordClassifier()
        self.deadline_parser = deadline_parser or DeadlineParser()

        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._pause = asyncio.Event()
        self._pause.set()  # set == running, cleared == paused
        self._lock = threading.Lock()
        self._start_lock = asyncio.Lock()

        # idle | running | paused | stopping | finalizing
        #
        # "finalizing" is new and it is not cosmetic. _run() used to hold
        # state == "running" through _maintenance(), which is a full-database
        # deadline audit, link repair and junk purge. On a 177 MB database that
        # is minutes of work AFTER every source has finished, during which the
        # dashboard said "scraping" and the scheduler's completion poll
        # (`while manager.state != "idle"`) kept waiting. Two different things
        # were sharing one word.
        self.state: str = "idle"
        self._lease: str | None = None       # worker_id while we hold the lease
        self.vertical_filter: set[str] = set()  # vertical-aware scraping (empty = keep all)
        self.on_complete = None   # optional async callback (set at app startup)
        self.logs: deque[str] = deque(maxlen=500)
        self.progress: dict[str, dict[str, Any]] = {}
        self.started_at: float | None = None
        # time.monotonic() of the last page event, overall and per source.
        # Read by the nightly health check to tell "slow" from "stuck".
        self.last_activity: float | None = None
        self.source_activity: dict[str, float] = {}
        self._watch_interval_s: float = 30.0     # how often sources are checked
        # Filled by app.main while idempotent startup repairs are running.
        # A dashboard scrape is accepted immediately, but its source work waits
        # for this task rather than racing the same SQLite writer.
        self.startup_maintenance_task: asyncio.Task | None = None

    # ------------------------------------------------------------- lifecycle
    async def start(
        self, sources: list[str] | None = None, verticals: list[str] | None = None,
        *, exclude_sources: set[str] | None = None,
        priority_sources: list[str] | None = None,
    ) -> None:
        async with self._start_lock:
            await self._start(
                sources, verticals, exclude_sources=exclude_sources,
                priority_sources=priority_sources,
            )

    async def _start(
        self, sources=None, verticals=None, *, exclude_sources=None,
        priority_sources=None,
    ) -> None:
        from app.services.remote_login import require_profile_free
        require_profile_free()
        if self._task and not self._task.done():
            raise RuntimeError("A scrape job is already running")

        # The in-process guard above only sees THIS process. Manual starts and
        # scheduled starts both come through here, so this is the one place a
        # cross-process lease has to be taken — see services/run_lock.py for
        # why max_instances=1 is not sufficient.
        scrapers = get_scrapers(sources or None)
        if exclude_sources:
            scrapers = [s for s in scrapers if s.name not in exclude_sources]
        # Operational pause/drop decisions apply to manual and scheduled runs.
        # Restore the directory entry before testing a retired source again.
        from app.services.directories import blocked_sources
        def directory_blocks():
            with session_scope() as db:
                return blocked_sources(db)
        held = await asyncio.to_thread(directory_blocks)
        scrapers = [s for s in scrapers if s.name not in held]
        for key in sorted(held.intersection(sources or held)):
            self._log(f"Skipping {key} - paused or dropped in website directory")
        # A source marked production_enabled=False must not run in a scheduled
        # all-source scrape.
        #
        # That field, and disabled_sources() beside it, were written in the
        # previous round and then read by NOTHING — a grep across the whole
        # backend found no caller outside the module that defines them. So
        # Devex, whose manifest says in as many words "Disabled until the access
        # question is answered", ran on every scheduled scrape exactly as
        # before, failed to fetch a single page exactly as before, and recorded
        # 'completed' exactly as before. A disable switch nobody reads is worse
        # than none: it makes people believe the source is off.
        #
        # Naming a source explicitly still runs it. An operator testing a fix
        # for the very defect that disabled it must not be blocked by the flag,
        # and `sources` is only ever non-empty because a person typed it.
        # DevelopmentAid is held out of scheduled runs again (2026-11-16) by
        # production_enabled=False in its manifest, the same switch every
        # other paused source uses. An admin can still start it by name.
        if not sources:
            # Longest-since-completed first. A nightly run that is stopped at
            # the end of its window never reaches the sources at the end of the
            # list; without this the same ones would miss out every night.
            scrapers = await asyncio.to_thread(self._least_recent_first, scrapers)
            blocked = disabled_sources(s.name for s in scrapers)
            if blocked:
                scrapers = [s for s in scrapers if s.name not in blocked]
                for key, why in sorted(blocked.items()):
                    self._log(f"Skipping {key} — held out of production: "
                              f"{why.splitlines()[0][:160]}")
            # Metered or otherwise time-sensitive scheduled sources can run
            # first without turning the request into an operator override.
            # This preserves all production-disable checks above.
            priorities = {
                name: index for index, name in enumerate(priority_sources or [])
            }
            if priorities:
                original_order = {s.name: index for index, s in enumerate(scrapers)}
                scrapers.sort(
                    key=lambda s: (
                        0 if s.name in priorities else 1,
                        priorities.get(s.name, original_order[s.name]),
                        original_order[s.name],
                    )
                )
        if not scrapers:
            raise RuntimeError(
                "Every requested source is held out of production. Name one "
                "explicitly to override, or clear production_enabled in "
                "services/source_manifest.py.")
        try:
            self._lease = await asyncio.to_thread(
                run_lock.acquire, label=f"{len(scrapers)} source(s)"
            )
        except run_lock.LeaseNotAcquired as exc:
            self._log(f"Scrape refused — {exc}")
            raise RuntimeError(str(exc)) from exc
        # Vertical-aware scraping: when set, only opportunities classified into a
        # selected vertical are persisted (everything else is filtered in-pipeline,
        # reducing unnecessary storage and downstream noise).
        self.vertical_filter: set[str] = {s for s in (verticals or []) if s in ALL_VERTICALS}
        self._stop.clear()
        self._pause.set()
        self.state = "running"
        self.logs.clear()
        self.started_at = time.monotonic()
        self.last_activity = self.started_at
        self.source_activity = {}
        self.progress = {
            s.name: {"display_name": s.display_name, "pages": 0, "found": 0, "saved": 0,
                     "new_live": 0,
                     "skipped_expired": 0, "duplicates": 0, "off_vertical": 0, "spam": 0,
                     "errors": 0, "status": "queued"}
            for s in scrapers
        }
        self._log(f"Starting scrape: {', '.join(s.display_name for s in scrapers)}")
        if self.vertical_filter:
            self._log(f"Vertical-aware mode: keeping only {', '.join(sorted(self.vertical_filter))}")
        self._task = asyncio.create_task(self._run_after_startup_maintenance(scrapers))

    async def _run_after_startup_maintenance(self, scrapers: list) -> None:
        maintenance = self.startup_maintenance_task
        if maintenance is not None and not maintenance.done():
            self._log(
                "Waiting for startup database maintenance to finish before "
                "saving scraped opportunities"
            )
            waiting_heartbeat = asyncio.create_task(self._heartbeat_loop())
            try:
                await maintenance
            except Exception:                                   # noqa: BLE001
                # Each maintenance pass already records its own failure. A
                # failed optional repair must not permanently block scraping.
                log.exception("startup maintenance ended with an error")
            finally:
                # `_run` starts the normal heartbeat below. Keep the lease
                # alive during this pre-run wait as well; startup repairs on a
                # production database can exceed the lease TTL.
                waiting_heartbeat.cancel()
                try:
                    await waiting_heartbeat
                except asyncio.CancelledError:
                    pass
        await self._run(scrapers)

    def pause(self) -> None:
        if self.state == "running":
            self._pause.clear()
            self.state = "paused"
            self._log("Scraping paused")

    def resume(self) -> None:
        if self.state == "paused":
            self._pause.set()
            self.state = "running"
            self._log("Scraping resumed")

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self.state = "stopping"
            self._log("Stop requested — finishing current pages…")
            self._stop.set()
            self._pause.set()  # unblock paused crawlers so they can exit

    # ------------------------------------------------------------- execution
    async def _run(self, scrapers: list[BaseScraper]) -> None:
        from app.services import english_only
        english_only.reset_run_budget()
        # Cap how many sources run at once. With ~80 configured sources, starting
        # them all together opened hundreds of simultaneous requests and browser
        # threads, which starved the event loop — /progress stopped responding and
        # the dashboard sat on "idle" while the scrape was plainly running.
        gate = asyncio.Semaphore(max(1, settings.max_concurrent_sources))

        async def _guarded(scraper: BaseScraper) -> None:
            async with gate:
                if self._stop.is_set():
                    self.progress[scraper.name]["status"] = "stopped"
                    return
                # Full scans have no wall-clock cutoff, but every source is
                # watched: one that stops producing pages is ended (see
                # _run_watched). Bounded mode adds the per-source time limit.
                timeout = max(60, settings.source_timeout_s)
                try:
                    if settings.full_source_scan:
                        await self._run_watched(scraper)
                    else:
                        await asyncio.wait_for(self._run_watched(scraper), timeout)
                except asyncio.TimeoutError:
                    prog = self.progress.get(scraper.name, {})
                    prog["status"] = "failed"
                    prog["timed_out"] = True
                    self._log(
                        f"[{scraper.display_name}] stopped after "
                        f"{timeout}s — the per-source time limit. Its worker "
                        f"may still be finishing the page it was on; the run "
                        f"is recorded as timed out either way, which is the "
                        f"honest answer and is not the same as 'completed'."
                    )

                except Exception:
                    prog = self.progress[scraper.name]
                    prog["status"] = "failed"
                    prog["errors"] += 1
                    log.exception("[%s] failed; continuing the remaining sources", scraper.name)

        heart = asyncio.create_task(self._heartbeat_loop())
        try:
            # A ceiling on the whole run: per-source limits alone do not bound
            # it (85 sources x the per-source limit is days), and a run still
            # going at the next scheduled slot makes that slot be skipped.
            whole_run = max(300, settings.run_timeout_s)
            try:
                # Rolling, not fixed batches: `gate` keeps at most
                # max_concurrent_sources running, and the next source starts as
                # soon as any one finishes. Fixed batches of five made every
                # batch wait for its slowest source while four slots sat idle.
                everything = asyncio.gather(*(_guarded(s) for s in scrapers))
                if settings.full_source_scan:
                    await everything
                else:
                    await asyncio.wait_for(everything, whole_run)
            except asyncio.TimeoutError:
                self._stop.set()          # let the crawl loops unwind
                self._log(
                    f"Scrape stopped after {whole_run}s — the whole-run time "
                    f"limit. Sources that had not started are left untouched "
                    f"and will run next time; raise LOP_RUN_TIMEOUT_S if the "
                    f"full set legitimately needs longer."
                )
        finally:
            heart.cancel()
            if settings.run_maintenance_after_scrape:
                # Distinct from "running": every source is done and no page is
                # being fetched. What remains is whole-database maintenance, and
                # calling that "scraping" is what made the dashboard sit on
                # "running" for minutes after the work finished.
                self.state = "finalizing"
                self._log("All sources finished — running post-scrape maintenance")
                try:
                    await asyncio.to_thread(self._maintenance)
                except Exception:
                    log.exception("post-scrape maintenance failed")
            if self._lease:
                await asyncio.to_thread(run_lock.release, self._lease)
                self._lease = None
            self.state = "idle"
            self._log("Scrape job completed")
            if self.on_complete is not None and not self._stop.is_set():
                try:
                    await self.on_complete()
                except Exception:
                    log.exception("post-scrape hook failed")

    async def _run_watched(self, scraper: BaseScraper) -> None:
        """Run one source, ending it if it stops making progress.

        A source that hangs (a request or browser call that never returns)
        holds its slot for ever. On 2026-10-14 the scrape sat at 9% for 18
        hours: every slot was held by a source that had stopped producing
        pages, so no other source could start. Here a source with no page
        event for source_stall_minutes is marked failed and cancelled, and its
        slot goes to the next source. 0 turns the watchdog off.
        """
        name = scraper.name
        stall_s = max(0, settings.source_stall_minutes) * 60
        self.source_activity[name] = time.monotonic()
        task = asyncio.create_task(self._run_source(scraper))
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=self._watch_interval_s)
                if done:
                    task.result()        # re-raise a crash for the caller
                    return
                idle = time.monotonic() - self.source_activity.get(name, 0)
                if not stall_s or idle < stall_s:
                    continue
                prog = self.progress.get(name, {})
                prog["status"] = "failed"
                prog["stalled"] = True
                prog["errors"] = prog.get("errors", 0) + 1
                self._log(
                    f"[{scraper.display_name}] no page finished for "
                    f"{idle / 60:.0f} min — treating it as stuck and ending it so "
                    f"the next source can start. Recorded as failed (stalled)."
                )
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):     # noqa: BLE001
                    pass
                return
        finally:
            if not task.done():
                task.cancel()

    async def _heartbeat_loop(self) -> None:
        """Keep the lease alive, and stop if we ever lose it.

        Losing the lease means something concluded this run was dead and gave it
        to another process. Carrying on would produce exactly the concurrent
        scrape the lease exists to prevent, so this stops the run rather than
        logging and hoping.
        """
        while True:
            await asyncio.sleep(run_lock.HEARTBEAT_S)
            if not self._lease:
                return
            try:
                alive = await asyncio.to_thread(run_lock.heartbeat, self._lease)
            except Exception:                                   # noqa: BLE001
                log.exception("[run-lock] heartbeat failed")
                continue        # a transient DB error is not proof we lost it
            if not alive:
                self._log(
                    "Lost the scrape lease — another process has taken it over. "
                    "Stopping this run to avoid two scrapes on one database."
                )
                self._lease = None
                self._stop.set()
                self._pause.set()
                return

    def _maintenance(self) -> None:
        """Repair passes that run after every scrape.

        audit_deadlines(), repair_links() and junk_rows() were all written,
        tested and documented — and never called by anything in the application.
        Three of the dashboard's visible faults were simply these three passes
        never running: closed calls staying live, links opening the wrong page,
        and rows titled "Skip to main content" sitting in the list. Wiring them
        in here is the fix; the functions themselves were already correct.
        """
        from app.services.deadline_audit import audit_deadlines
        from app.services.links import purge_junk_rows, repair_links

        deadlines = audit_deadlines()
        if deadlines.get("stale_ongoing"):
            self._log(
                f"Maintenance: retired {deadlines['stale_ongoing']} undated listing(s) "
                f"no source has shown for {settings.ongoing_max_age_days} days"
            )
        if deadlines.get("expired"):
            self._log(f"Maintenance: marked {deadlines['expired']} passed-deadline row(s) expired")

        links = repair_links()
        if links.get("cleared") or links.get("rewritten"):
            self._log(
                f"Maintenance: cleared {links['cleared']} unusable link(s), "
                f"rewrote {links['rewritten']}"
            )

        junk = purge_junk_rows()
        if junk:
            self._log(f"Maintenance: removed {junk} row(s) that were page furniture, not opportunities")

        from app.services.data_integrity import maintain_database
        self._log(f"Identity maintenance: {maintain_database()}")

        # Find the source's own PDF for newly saved opportunities. Its own
        # try/except: a slow or failing site must not fail the maintenance pass.
        if settings.pdf_discovery_enabled:
            from app.services.opportunity_pdf import discover_pdfs
            try:
                self._log(f"PDF discovery: {discover_pdfs()}")
            except Exception:                                   # noqa: BLE001
                log.exception("PDF discovery failed")

    async def _run_source(self, scraper: BaseScraper) -> None:
        prog = self.progress[scraper.name]
        prog["status"] = "running"
        self.__dict__.setdefault("_reject_reasons", {}).pop(scraper.name, None)
        run_id = await asyncio.to_thread(self._open_run, scraper.display_name, scraper.name)

        # Per-source stop: lets one source finish early (stale pages) without
        # stopping the others. Mirrors the global stop event.
        source_stop = asyncio.Event()

        async def _mirror_global_stop() -> None:
            await self._stop.wait()
            source_stop.set()

        mirror = asyncio.create_task(_mirror_global_stop())

        async def on_progress(event: str, payload: dict) -> None:
            # Every branch below only WRITES A LOG LINE. None of it is
            # allowed to fail the run.
            #
            # World Bank crashed here on every single run: its rewritten
            # crawl() emitted pages_end without a "page" key, this read
            # payload["page"], and KeyError propagated out of the source
            # task. The scrape had already found and saved 601 records —
            # the run was marked "failed" purely because the final
            # progress message could not be formatted.
            now = time.monotonic()
            self.last_activity = now
            self.source_activity[scraper.name] = now
            try:
                await _on_progress(event, payload)
            except Exception:                                  # noqa: BLE001
                log.warning("[%s] progress event %r could not be reported "
                            "(payload keys: %s) — the scrape itself is "
                            "unaffected", scraper.display_name, event,
                            ", ".join(sorted(payload)), exc_info=True)

        async def _on_progress(event: str, payload: dict) -> None:
            if event == "page_start":
                self._log(f"[{scraper.display_name}] scraping page {payload['page']}…")
            elif event == "page_done":
                prog["pages"] = payload["page"]
                self._log(f"[{scraper.display_name}] page {payload['page']}: found {payload['found']} listings")
            elif event == "pages_end":
                self._log(
                    f"[{scraper.display_name}] pagination exhausted at page {payload['page']} — "
                    f"every available page was scraped"
                )
            elif event == "page_error":
                prog["errors"] += 1
                self._log(f"[{scraper.display_name}] page {payload['page']} failed — skipped")

        crash = ""
        stale_streak = 0
        # None = use the global default; 0 = never stop early (walk to the end
        # of pagination). `or` would have treated 0 as "unset", so test for None.
        override = scraper.stale_page_streak_override
        stale_limit = 0 if settings.full_source_scan else (settings.stale_page_streak if override is None else override)
        # A few archive-style sources (FundsForNGOs: newest-first, thousands of
        # posts, most of a night to walk) stop once they reach posts already
        # stored, even in full-scan mode. Nothing new on the first pages means
        # nothing new deeper down.
        incremental = getattr(scraper, "incremental_stale_pages", None)
        if incremental:
            stale_limit = int(incremental)
            self._log(
                f"[{scraper.display_name}] new-posts-only mode — stops after "
                f"{stale_limit} page(s) in a row with nothing new"
            )
        elif stale_limit == 0:
            self._log(
                f"[{scraper.display_name}] full-archive mode — walking every page "
                f"(already-seen pages don't stop the crawl; this takes a while)"
            )
        try:
            async for batch in scraper.crawl(source_stop, self._pause, on_progress):
                prog["found"] += len(batch)
                # Store a big page in chunks, and count every stored chunk as
                # progress. UNDP (~500 notices) and UNGM (~1,500+) put their
                # whole list on ONE page, and storing a row takes about 2 s,
                # so one page took 20 minutes to well over an hour to store in
                # a single call. The stall watchdog heard nothing for that
                # long and ended the source as "stuck" at 30 minutes, losing
                # the page. Chunks also hold the SQLite write lock for seconds
                # rather than minutes ("database is locked" crashes).
                saved = new_live = expired = dupes = spam = rejected = 0
                step = max(1, int(settings.ingest_chunk_rows))
                for start in range(0, len(batch), step):
                    ingest_counts = await asyncio.to_thread(
                        self._ingest, batch[start:start + step], scraper.curated, scraper.name)
                    # Storing a chunk is progress too.
                    self.last_activity = self.source_activity[scraper.name] = time.monotonic()
                    # Keep compatibility with source-policy tests and any local
                    # extension that stubs the historical five-count contract.
                    # The real ingest path returns the sixth, explicit live count.
                    if len(ingest_counts) == 6:
                        c_saved, c_live, c_expired, c_dupes, c_spam, c_rejected = ingest_counts
                    else:
                        c_saved, c_expired, c_dupes, c_spam, c_rejected = ingest_counts
                        c_live = c_saved
                    saved += c_saved
                    new_live += c_live
                    expired += c_expired
                    dupes += c_dupes
                    spam += c_spam
                    rejected += c_rejected
                    if len(batch) > step:
                        prog["stored_rows"] = min(len(batch), start + step)
                        self._log(
                            f"[{scraper.display_name}] stored rows "
                            f"{start + 1}-{min(len(batch), start + step)} of {len(batch)}"
                        )
                prog["saved"] += saved
                prog["new_live"] = prog.get("new_live", 0) + new_live
                prog["skipped_expired"] += expired
                prog["duplicates"] += dupes
                prog["spam"] += spam
                prog["rejected"] = prog.get("rejected", 0) + rejected
                # "found 30, saved 0" is unreadable without this. Every dropped
                # row now has a stated reason, so a run that looks like it did
                # nothing can be told apart from one that found only repeats.
                if not saved and batch:
                    self._log(
                        f"[{scraper.display_name}] page yielded {len(batch)}, saved 0 "
                        f"(duplicates {dupes}, expired {expired}, spam {spam}, "
                        f"not an opportunity {rejected}, "
                        f"off-vertical {prog.get('off_vertical', 0)})"
                    )
                if rejected:
                    self._log(
                        f"[{scraper.display_name}] rejected {rejected} row(s) that are "
                        f"not opportunities or have no link to one"
                    )
                if expired:
                    verb = "archived" if settings.keep_expired else "skipped"
                    self._log(f"[{scraper.display_name}] {verb} {expired} closed listing(s)")
                if saved:
                    self._log(
                        f"[{scraper.display_name}] stored {saved} new record(s); "
                        f"{new_live} are live in the opportunity dashboard"
                    )

                # Listings are newest-first: N pages in a row with nothing new
                # means everything deeper is older (expired or already saved).
                stale_streak = stale_streak + 1 if (saved == 0 and batch) else 0
                if stale_limit and stale_streak >= stale_limit:
                    self._log(
                        f"[{scraper.display_name}] {stale_streak} consecutive pages with "
                        f"nothing new — stopping this source (only older content ahead)"
                    )
                    source_stop.set()
            # Final status is decided from the evidence below. A recovered
            # pagination error is a warning, not proof that the whole source
            # failed (UNDP and Bond both extracted hundreds of rows and were
            # still painted red because one fallback request failed).
            prog["status"] = "stopped" if self._stop.is_set() else "completed"
        except Exception as exc:                                # noqa: BLE001
            log.exception("[%s] source crashed", scraper.name)
            prog["status"] = "failed"
            prog["errors"] += 1
            crash = f"{type(exc).__name__}: {exc}"
        finally:
            # THE ONE LINE THAT STOPS AN ORPHANED WORKER THREAD.
            #
            # Four scrapers do their fetching in a daemon thread that feeds an
            # unbounded Queue, and the only way to ask that thread to stop is
            # this Event — every one of them checks `stop_event.is_set()`
            # between pages.
            #
            # `_guarded` wraps this coroutine in
            # `asyncio.wait_for(..., source_timeout_s)`. When that fires the
            # coroutine is cancelled and this `finally` runs, but until now it
            # only cancelled the mirror task. The Event was never set, so the
            # thread never learned the run was over: it carried on fetching and
            # parsing, and carried on `queue.put()`-ing into a queue nobody was
            # draining any more.
            #
            # That is one thread's worth of CPU and an unbounded queue of page
            # payloads, per timed-out source, held until the process restarts.
            # It is the reason a worker that starts at ~150 MB reaches 1.6 GB
            # while `ps` shows no browser — the JSON sources need no Chromium.
            #
            # Setting it here is safe on every path. On normal completion the
            # crawl has already finished and this is a no-op; on timeout or
            # crash it is what lets the thread reach its own `finally`, close
            # its browser or HTTP client, and exit.
            # Decide whether this run was STOPPED before signalling the worker
            # below. The signal is sent on every exit path, so reading the
            # Event after it made every run that found 0 rows look stopped by a
            # user, and hid the real reason (blocked, parser broken, empty).
            was_stopped = self._stop.is_set()
            source_stop.set()
            mirror.cancel()
            # What the run actually observed. Scrapers that record transport
            # detail expose it as `last_probe`; the ones that do not yet leave
            # those fields None, and the classifier degrades to the page/extract
            # counts rather than inventing a status code.
            probe = getattr(scraper, "last_probe", None) or {}
            observed_pages = max(
                int(prog.get("pages", 0)),
                int(probe.get("pages_fetched", 0)),
                # Bespoke/API scrapers do not all emit page_done. Extracting a
                # record is nevertheless positive proof that a response was read.
                1 if prog.get("found", 0) else 0,
            )
            evidence = Evidence(
                pages_fetched=observed_pages,
                extracted=prog["found"],
                saved=prog["saved"],
                duplicates=prog.get("duplicates", 0),
                rejected=prog.get("rejected", 0),
                expired=prog["skipped_expired"],
                first_http_status=probe.get("first_http_status"),
                last_http_status=probe.get("last_http_status"),
                final_url=probe.get("final_url", ""),
                page_title=probe.get("page_title", ""),
                response_bytes=probe.get("response_bytes", 0),
                body_sample=probe.get("body_sample", ""),
                attempts=probe.get("attempts", 0),
                fetch_mode=probe.get("fetch_mode",
                                     "browser" if scraper.requires_js else "http"),
                empty_proof=probe.get("empty_proof", ""),
                all_notices_closed=probe.get("all_notices_closed", False),
                structure_signature=probe.get("structure_signature", ""),
                last_good_signature=await asyncio.to_thread(self._last_good_signature, scraper),
                expected_container_present=probe.get("expected_container_present"),
                extraction_strategy=probe.get("extraction_strategy", ""),
                page_wall=probe.get("page_wall", ""),
                reject_reasons=self._rejection_reasons(scraper.name),
                cancelled=was_stopped,
                exception=crash,
            )
            outcome, _, outcome_message = classify(evidence)
            prog["outcome"] = outcome.value
            prog["outcome_message"] = outcome_message
            prog["next_action"] = outcome.next_action
            prog["pages"] = observed_pages
            if outcome is Outcome.CANCELLED:
                prog["status"] = "stopped"
            elif outcome.is_healthy:
                prog["status"] = "completed"
                if prog.get("errors"):
                    prog["warnings"] = prog["errors"]
            else:
                prog["status"] = "failed"
            if prog.get("stalled"):
                # Ended by the per-source watchdog (_run_watched). Rows it read
                # before hanging can make the evidence look healthy, but the
                # source did not finish: keep it failed so it is investigated.
                prog["status"] = "failed"
            await asyncio.to_thread(self._close_run, run_id, prog, evidence)
            # When closed listings are archived they are *included* in `saved`,
            # so reporting them as a separate addend made the totals look wrong
            # ("3536 found = 3024 saved + 3277 expired + 512 dupes").
            closed_note = (
                f" (of which {prog['skipped_expired']} already closed)"
                if settings.keep_expired else
                f" + {prog['skipped_expired']} expired skipped"
            )
            self._log(
                f"[{scraper.display_name}] {prog['status']} — {prog['found']} found; "
                f"{prog['saved']} new stored, {prog.get('new_live', 0)} new live"
                f"{closed_note}; {prog['duplicates']} already in database"
            )

    # -------------------------------------------------------------- pipeline
    def _note_rejection(self, source_key: str, reason: str) -> None:
        """Tally WHY a row was dropped, per source, for the run's message.

        The monthly report flagged sources such as ISTI (19 of 19) whose every
        row was rejected. "19 rejected" cannot say whether the page lists no
        open calls or the filter is throwing real calls away; the reasons can.
        """
        book = self.__dict__.setdefault("_reject_reasons", {})
        book.setdefault(source_key or "", Counter())[reason or "unspecified"] += 1

    def _rejection_reasons(self, source_key: str) -> str:
        book = self.__dict__.get("_reject_reasons", {})
        tally = book.get(source_key or "")
        if not tally:
            return ""
        return ", ".join(f"{why} {n}" for why, n in tally.most_common(4))

    def _ingest(self, batch: list[RawOpportunity],
                curated: bool = False,
                source_key: str = "") -> tuple[int, int, int, int, int, int]:
        """One page of scraped rows -> rows in the database.

        normalise deadline -> mark expired -> classify (category, verticals,
        work type, study type) -> optional vertical filter -> normalise
        geography/organisation/amount -> reject spam -> fingerprint -> dedupe
        -> insert.

        Returns (stored, new_live, expired, duplicates, spam, rejected) so the caller can
        say *why* a page produced no new rows. "found 30, saved 0" is unreadable
        without those numbers — repeats, closed calls and junk are different
        situations and only some of them are a problem.

        `curated` comes from the scraper (BaseScraper.curated) and says whether
        this source's page contains opportunities and nothing else. It relaxes
        the vocabulary half of the opportunity gate, never the furniture or
        page-type half.

        `source_key` is the registry name. It selects this source's contract,
        which is what lets a record be judged on the source's OWN fields
        (record_type, source_status) before any of its prose is read.
        """
        saved = new_live = expired = dupes = spam = rejected = 0
        undated = rolling_rows = unassessed = 0
        # Rows that were already stored WITHOUT a deadline and gained one on
        # this pass. Counted and logged because it is otherwise invisible: the
        # run reports "0 new saved" either way, and a fix that repairs 1,274
        # rows would look exactly like a fix that repaired none.
        dated_late = 0
        from app.scrapers.registry import SCRAPER_REGISTRY
        from app.services.review_queue import PROTECTED_CONFIDENCE
        refresh_rows = bool(
            (getattr(SCRAPER_REGISTRY.get(source_key or ""), "config", None) or {})
            .get("refresh_on_reseen"))
        out_of_scope = 0
        expired_samples: list[str] = []
        from app.services.actionable import application_today
        today = application_today()
        batch_uids: set[str] = set()  # catch duplicates within the same batch too
        from app.services.award_benefit import dashboard_categories, is_award_call, keep_award
        enabled_categories = set(dashboard_categories())
        contract = contract_for(source_key or "",
                                batch[0].source_website if batch else "")
        for raw in batch:
            source_documents = [
                {str(k): str(v) for k, v in row.items() if v is not None}
                for row in raw.source_documents
                if isinstance(row, dict) and str(row.get("url", "")).startswith(("http://", "https://"))
                and not is_site_chrome_document(row)
            ]
            documents_json = json.dumps(source_documents, ensure_ascii=False) \
                if (source_documents or raw.documents_checked) else None
            primary_pdf = next(
                (row["url"] for row in source_documents
                 if row.get("kind", "").casefold() == "pdf"
                 or ".pdf" in row.get("url", "").casefold()),
                None,
            )
            deadline = self.deadline_parser.parse(raw.deadline_raw, dayfirst=raw.dayfirst)
            # 9999-12-31 is DevelopmentAid's "no closing date". Parsed
            # literally it produced deadlines in the year 9999 and a
            # countdown of 2.9 million days. Treat it as no deadline, which
            # is what the source meant, and let the ongoing logic below
            # handle it from there.
            if is_sentinel(deadline):
                deadline = None
            # Three states, not two. Conflating the last two is what put
            # closed calls on the dashboard as permanent "Ongoing" rows.
            #
            #   dated    a date we could read  -> Active or Expired, decided
            #                                    by the date and nothing else
            #   rolling  the source SAYS there is no closing date  -> Active
            #   unknown  no date, and no such statement            -> Active
            #                                    for now, retired by
            #                                    audit_deadlines() once the
            #                                    source stops listing it
            #
            # "unknown" must not be treated as expired: that would hide every
            # row from a funder page that simply does not print dates. And it
            # must not be treated as rolling either: that is immortality, and
            # it is the bug being fixed. It is a lease, renewed every time a
            # scrape sees the row again (last_seen) and allowed to lapse
            # after LOP_ONGOING_MAX_AGE_DAYS.
            rolling = deadline is None and (
                self.deadline_parser.is_ongoing(raw.deadline_raw) or raw.assume_active
            )
            # Undated rows are tallied at INSERT, below — see the note
            # there. Counting them at this point included rows the gates
            # went on to drop, so the log reported "kept live" about rows
            # that were never written.
            # Record the state as evidence, not as a guess. "the source
            # said rolling" and "we could not read a date" are different
            # claims and get different confidence markers, so a later audit
            # can tell which rows rest on the source's word and which rest
            # on our parser giving up.
            #
            # classify_deadline lives in services/actionable.py alongside
            # the rule that READS these values. Writing a second copy here
            # is how the two drift until a row is stored in a state the
            # rule does not expect.
            d_state, d_confidence = classify_deadline(
                raw.deadline_raw, deadline, rolling)
            is_expired = deadline is not None and deadline < today
            if is_expired:
                expired += 1
                if len(expired_samples) < 3:
                    expired_samples.append(
                        f"{raw.title[:48]!r} (deadline: {deadline or raw.deadline_raw or 'none'})"
                    )
                # Keep them unless configured otherwise. Dropping closed calls
                # threw away thousands of records per run and made "found" vastly
                # exceed "saved"; they're stored with status=Expired instead, so
                # the dashboard's Active view is unchanged but nothing is lost.
                if not settings.keep_expired:
                    continue

            # English only. A row scraped in another language is swapped for
            # the source's English edition of the same page when there is one
            # (see services/english_only.py); otherwise it is not stored.
            # Runs before classification, which reads English.
            verdict = english_only.ensure_english(raw, expired=is_expired)
            if not verdict.keep:
                if not is_expired:          # closed rows are already counted
                    rejected += 1
                    self._note_rejection(source_key, "not English, no English version")
                log.debug("[%s] %s: %s", raw.source_website, verdict.reason,
                          (raw.title or "")[:60])
                continue
            if verdict.switched:
                log.info("[%s] stored the English edition instead of %s: %s",
                         raw.source_website, verdict.lang, verdict.raw.title[:60])
                raw = verdict.raw

            # Prefer the source's structured notice type over a scraper's
            # broad page-level hint.  A page can be called "grants" and
            # still contain an RFP; the record type describes this row.
            category_hint = (
                category_hint_for_record_type(raw.record_type)
                or raw.category_hint
            )
            rule_category = self.classifier.classify(
                raw.title, raw.summary, category_hint)
            vertical_body = " ".join(filter(None, [raw.summary, raw.vertical, raw.eligibility]))
            hierarchy = classify_hierarchy(
                raw.title,
                raw.summary,
                raw.eligibility,
                raw.organization,
                raw.location,
                raw.country,
                raw.region,
                raw.source_website,
                rule_category,
            )
            category = hierarchy.category
            vertical_tags = list(hierarchy.verticals)
            if "Social Business" in hierarchy.archetypes:
                vertical_tags.append(VERTICAL_SOCIAL_BUSINESS)
            non_cms_brands = [brand for brand in hierarchy.brands if brand != "CMS"]
            if self.vertical_filter and not (set(vertical_tags) & self.vertical_filter):
                self._count_off_vertical(raw.source_website)
                continue
            clean_country, clean_region = normalize_geo(raw.country, raw.region)
            # Sources that publish a funder field win; for the ones that
            # don't (FundsForNGOs names it only in prose) recover it from
            # the text rather than leaving the column blank.
            organization = tidy_organization(raw.organization)
            if not organization:
                organization = extract_organization(raw.summary, raw.title)
            # Same pattern for the amount: use the source's figure when it
            # gave one (stripped of page furniture), else read it out of the
            # listing text, which is where most sources state it.
            amount = clean_amount(raw.funding_amount)
            if not amount:
                amount = extract_amount(raw.summary, raw.title)
            # Public tender boards accept submissions, and some of what is
            # submitted is advertising. Dropped here rather than filtered in
            # the UI, so it never reaches the database, the digests or the
            # counts.
            if is_spam(raw.title, raw.summary):
                spam += 1
                log.debug("[%s] spam listing skipped: %s",
                          raw.source_website, (raw.title or "")[:60])
                continue

            # A link that opens the call itself is not a nice-to-have, it is
            # the product. A row without one used to be stored anyway with an
            # empty opportunity_url, and services/links.resolve_link then
            # handed the reader a web search — so the dashboard was full of
            # entries that opened a search page instead of an opportunity.
            # There is nothing useful to keep in such a row: the title alone
            # is not a lead.
            if settings.require_usable_link and not is_usable_link(
                    raw.opportunity_url, raw.website):
                rejected += 1
                self._note_rejection(source_key, "no usable link")
                log.debug("[%s] no usable link, row dropped: %s",
                          raw.source_website, (raw.title or "")[:60])
                continue

            # What does the SOURCE say this record is?
            #
            # This runs before the prose gate below because it is the check
            # that gate structurally cannot make. World Bank's feed is
            # mostly contract awards, and an award reads exactly like an
            # open tender — "Award of Contract for Supervision Services" is
            # a real notice title on both. No amount of title reading
            # separates them; the record's own notice_type does, instantly.
            #
            # It is a no-op unless the scraper supplied record_type or
            # source_status, and an unrecognised status is UNKNOWN rather
            # than closed. A source that says nothing must not have silence
            # read as a reason to discard its rows. See
            # services/source_manifest.py.
            keep_scope, scope_why = record_is_in_scope(
                contract, raw.record_type, raw.source_status)
            if not keep_scope:
                out_of_scope += 1
                rejected += 1
                self._note_rejection(source_key, f"out of scope ({scope_why})")
                log.debug("[%s] out of scope (%s): %s", raw.source_website,
                          scope_why, (raw.title or "")[:60])
                continue

            # Is this actually an opportunity? Most sources are scraped by
            # harvesting every link on a page, so without this a funder's
            # news post, programme page or "our grantees" card is stored as
            # a fundable call. See services/opportunity_gate.py — curated
            # boards skip the vocabulary test but not the rest.
            if settings.strict_opportunity_gate:
                keep, why = is_opportunity(
                    raw.title, raw.summary, raw.opportunity_url,
                    str(getattr(category, "value", category) or ""), curated)
                if not keep:
                    rejected += 1
                    self._note_rejection(source_key, why)
                    log.debug("[%s] rejected (%s): %s", raw.source_website,
                              why, (raw.title or "")[:60])
                    continue

            # Awards (2026-11-30): an award or prize people apply for is kept
            # only when it gives money or funding, and is then stored as an
            # Award. A trophy / certificate-only award, or one that does not
            # say, is not stored. RFP/Tender rows are never re-labelled.
            if settings.award_category_enabled and category not in (Category.RFP, Category.TENDER) \
                    and is_award_call(raw.title):
                if keep_award(raw.title, raw.summary, raw.eligibility, raw.funding_amount):
                    category = Category.AWARD
                else:
                    rejected += 1
                    self._note_rejection(source_key, "award without prize money or funding")
                    log.debug("[%s] rejected (award without money): %s",
                              raw.source_website, (raw.title or "")[:60])
                    continue

            # The platform's working scope is intentionally narrow.  A
            # curated board may contain adjacent record types, and a page
            # hint may still fail to identify the row; neither should turn
            # an Other/Challenge into stored dashboard inventory.
            if category.value not in enabled_categories:
                rejected += 1
                self._note_rejection(source_key,
                                     f"category {category.value} outside dashboard scope")
                log.debug("[%s] rejected (category outside dashboard scope): %s",
                          raw.source_website, (raw.title or "")[:60])
                continue

            # Classification and parsing run before taking SQLite's write lock.
            # Keep identity checks and insertion atomic, but commit each row so
            # other sources, the lease heartbeat and account writes can proceed.
            with immediate_session_scope() as db:
                uid = make_unique_id(raw.title, organization, deadline, raw.opportunity_url, raw.source_website)

                existing = db.execute(
                    select(Opportunity.id, Opportunity.deadline, Opportunity.summary,
                           Opportunity.eligibility, Opportunity.documents_json,
                           Opportunity.deadline_raw, Opportunity.deadline_checked_at,
                           Opportunity.deadline_confidence, Opportunity.title,
                           Opportunity.verticals_source)
                    .where(Opportunity.unique_id == uid)
                ).one_or_none()
                exists = existing[0] if existing else None
                if exists is None and uid not in batch_uids and db.execute(
                        select(Opportunity.id)
                        .where(Opportunity.unique_id == f"merged:{uid}")
                ).first() is not None:
                    # This copy was folded into another lead as a duplicate
                    # (scripts/lead_accuracy_audit.py keeps its identity as
                    # "merged:<identity>"). Seeing it again must not bring it
                    # back as a new row.
                    dupes += 1
                    continue
                if exists is None and uid not in batch_uids:
                    from app.services.cross_source_duplicates import already_present
                    if already_present(db, dict(title=raw.title, organization=organization,
                            deadline=deadline, country=clean_country, category=category,
                            source_website=raw.source_website, summary=raw.summary,
                            eligibility=raw.eligibility, funding_amount=amount)):
                        dupes += 1
                        log.info('Cross-source duplicate skipped: %s — %s', raw.source_website, raw.title)
                        continue
                if uid in batch_uids or exists is not None:
                    dupes += 1
                    if exists is not None:
                        # A duplicate is not nothing: it is proof the source is
                        # still publishing this call today. Recording that is
                        # what lets an undated "Ongoing" row be retired later,
                        # once the source stops returning it. Before this, a
                        # duplicate was simply dropped and no row ever aged.
                        fields = {"last_seen": datetime.now(timezone.utc)}

                        # A signed-in source can expose the descriptive text
                        # and attachments only after an account/session upgrade.
                        # Re-scraping must enrich the existing row instead of
                        # throwing those newly visible fields away as a duplicate.
                        if not existing[2] and raw.summary:
                            fields["summary"] = raw.summary
                        if not existing[3] and raw.eligibility:
                            fields["eligibility"] = raw.eligibility
                        # Replace a missing, empty or site-footer-only list
                        # (stored when a detail page was read before it had
                        # rendered). A real list already stored is kept.
                        stored_docs = existing[4]
                        replaceable = (stored_docs is None
                                       or stored_docs.strip() in ("", "[]")
                                       or is_site_chrome_document(stored_docs))
                        if documents_json is not None and replaceable and (
                                stored_docs is None or source_documents
                                or is_site_chrome_document(stored_docs)):
                            fields["documents_json"] = documents_json
                            if not source_documents and is_site_chrome_document(stored_docs or ""):
                                # Nothing new found: keep the stored list minus
                                # the footer files rather than wiping a real one.
                                try:
                                    kept = [d for d in json.loads(stored_docs)
                                            if isinstance(d, dict)
                                            and not is_site_chrome_document(d)]
                                except (ValueError, TypeError):
                                    kept = []
                                fields["documents_json"] = json.dumps(kept, ensure_ascii=False)
                                primary_pdf = primary_pdf or next(
                                    (d.get("url") for d in kept
                                     if ".pdf" in str(d.get("url", "")).casefold()), None)
                            if not primary_pdf and is_site_chrome_document(stored_docs or ""):
                                # The stored "official PDF" was the footer file.
                                fields.update(pdf_url=None)
                            if primary_pdf:
                                fields.update(
                                    pdf_url=primary_pdf[:1024],
                                    pdf_status="found",
                                    pdf_checked_at=datetime.now(timezone.utc),
                                )
                            elif raw.documents_checked:
                                fields.update(
                                    pdf_status="none",
                                    pdf_checked_at=datetime.now(timezone.utc),
                                )

                        # A newly-readable deadline is the same kind of fact,
                        # and without this it was thrown away.
                        #
                        # The deadline is deliberately not part of unique_id —
                        # it is an attribute, not identity — so a row whose date
                        # we could not read before and can read now arrives here
                        # as a duplicate, gets its last_seen bumped, and loses
                        # the date. UNDP Procurement made that concrete: fixing
                        # extraction took its rows from 0.4% dated to 100%, and
                        # not one of the 1,274 already stored would have gained
                        # a deadline, because every one of them comes back as a
                        # duplicate. The dashboard would have looked identical
                        # after the fix.
                        #
                        # A missing date never erases a stored one. A newly
                        # parsed, explicit source date does replace an older
                        # date for the SAME stable notice identity. Funders
                        # commonly extend or correct deadlines; refusing that
                        # update left the dashboard showing an obsolete date.
                        # Raw source text and check time make it auditable.
                        # A date a person corrected by hand (review queue,
                        # "human" confidence) is never replaced by a scrape.
                        deadline_changed = (
                            deadline is not None
                            and bool((raw.deadline_raw or "").strip())
                            and existing[1] != deadline
                            and (existing[7] or "") not in PROTECTED_CONFIDENCE
                        )
                        if deadline_changed:
                            fields.update(
                                deadline=deadline,
                                deadline_state=d_state.value,
                                deadline_raw=(raw.deadline_raw or "")[:256],
                                deadline_confidence=d_confidence,
                                deadline_convention=("dayfirst" if raw.dayfirst
                                                     else "monthfirst"),
                                deadline_checked_at=datetime.now(timezone.utc),
                            )
                            dated_late += 1

                            # And put it back in the live list if a stale-row
                            # sweep had already retired it.
                            #
                            # Filling the date is not enough on its own.
                            # audit_deadlines() marks an UNDATED row EXPIRED
                            # once it has gone unseen for longer than
                            # LOP_ONGOING_MAX_AGE_DAYS, and the ordinary view
                            # requires status == ACTIVE. So a repaired row
                            # would carry a perfectly good future deadline and
                            # remain invisible — which is exactly the shape of
                            # the bug this whole repair exists to undo.
                            #
                            # Apply status from the current source date in both
                            # directions. An extension reactivates a previously
                            # closed row; a correction to an earlier/past date
                            # expires it immediately rather than waiting for the
                            # nightly audit.
                            fields["status"] = (Status.EXPIRED if is_expired
                                                else Status.ACTIVE)
                        if refresh_rows:
                            # A board whose listing row is the whole record
                            # (sources.json "refresh_on_reseen"): its own
                            # title and summary replace what an older parser
                            # stored. UNDP rows were stored with all six cells
                            # run together as the title and the first notice's
                            # text as every summary.
                            fresh_title = (raw.title or "").strip()[:500]
                            if fresh_title and fresh_title != existing[8]:
                                fields["title"] = fresh_title
                            if raw.summary and raw.summary != existing[2]:
                                fields["summary"] = raw.summary
                            # UNDP's labelled Process field is stronger evidence
                            # than the old generic Grant hint. Refresh all
                            # automatic hierarchy fields so a re-scrape repairs
                            # existing RFP/RFQ/ITB rows as well as new ones.
                            # Human-reviewed routing remains protected.
                            if existing[9] != HUMAN_VERTICALS_SOURCE:
                                fields.update(
                                    category=category,
                                    verticals=verticals_to_str(vertical_tags),
                                    archetypes=", ".join(hierarchy.archetypes),
                                    brands=brands_to_str(non_cms_brands),
                                    brand_scores=hierarchy.scores_json("brands"),
                                    brand_evidence=hierarchy.evidence_json(),
                                    brand_classification_version=hierarchy.version,
                                    verticals_source="auto",
                                    classification_status=hierarchy.status,
                                    classification_source=hierarchy.source,
                                    classification_version=hierarchy.version,
                                    vertical_scores=hierarchy.scores_json("verticals"),
                                    classification_evidence=hierarchy.evidence_json(),
                                    classified_at=datetime.now(timezone.utc),
                                    work_type=classify_work_type(raw.title, vertical_body),
                                    study_type=classify_study_type(raw.title, vertical_body),
                                )
                            if clean_country:
                                fields.update(
                                    country=clean_country,
                                    region=clean_region,
                                    location=(raw.location or clean_country),
                                )
                        db.execute(
                            update(Opportunity)
                            .where(Opportunity.id == exists)
                            .values(**fields)
                        )
                    continue
                batch_uids.add(uid)

                db.add(Opportunity(
                    unique_id=uid,
                    title=raw.title.strip(),
                    organization=organization,
                    # Keeps the two columns cleanly separated: region names and
                    # title artifacts never land in country, aliases collapse,
                    # and region is inferred from a known country.
                    country=clean_country,
                    region=clean_region,
                    funding_type=raw.funding_type,
                    vertical=raw.vertical,
                    verticals=verticals_to_str(vertical_tags),
                    archetypes=", ".join(hierarchy.archetypes),
                    brands=brands_to_str(non_cms_brands),
                    brand_scores=hierarchy.scores_json("brands"),
                    brand_evidence=hierarchy.evidence_json(),
                    brand_classification_version=hierarchy.version,
                    verticals_source="auto",
                    classification_status=hierarchy.status,
                    classification_source=hierarchy.source,
                    classification_version=hierarchy.version,
                    vertical_scores=hierarchy.scores_json("verticals"),
                    classification_evidence=hierarchy.evidence_json(),
                    classified_at=datetime.now(timezone.utc),
                    # Routing axis: research assignments and delivery work go to
                    # different teams even when both are filed as "RFP".
                    work_type=classify_work_type(raw.title, vertical_body),
                    study_type=classify_study_type(raw.title, vertical_body),
                    category=category,
                    deadline=deadline,
                    # Phase 4 added these columns and backfilled the existing
                    # rows, but nothing wrote them on INSERT — so every row
                    # scraped since then stored deadline_state NULL. For a row
                    # WITH a date that is harmless (the rule infers DATED from
                    # the date). For an undated row it is not: NULL state plus
                    # NULL deadline reads as UNKNOWN, which is not actionable,
                    # and the row vanishes from every dashboard view. New
                    # rolling rows were being hidden by the fix meant to stop
                    # closed rows being shown.
                    deadline_state=d_state.value,
                    # The source's own words, kept verbatim. This is what makes
                    # a confirmed day/month inversion re-parseable instead of
                    # re-scrapeable — see scripts/deadline_convention_audit.py.
                    deadline_raw=(raw.deadline_raw or "")[:256],
                    deadline_confidence=d_confidence,
                    # Which convention the parser was told to use. Without it,
                    # a later correction cannot tell which rows were affected.
                    deadline_convention="dayfirst" if raw.dayfirst else "monthfirst",
                    deadline_checked_at=datetime.now(timezone.utc),
                    website=raw.website,
                    # Store a link only if it actually points at this call. A
                    # bare slug, a mailto:, or a bare domain sends the reader to
                    # a homepage and costs more trust than an absent link does.
                    opportunity_url=(
                        canonical_link(raw.opportunity_url)
                        if is_usable_link(raw.opportunity_url, raw.website) else ""
                    ),
                    summary=raw.summary,
                    location=raw.location,
                    eligibility=raw.eligibility,
                    funding_amount=amount,
                    documents_json=documents_json,
                    pdf_url=(primary_pdf[:1024] if primary_pdf else None),
                    pdf_status=("found" if primary_pdf else
                                "none" if raw.documents_checked else None),
                    pdf_checked_at=(datetime.now(timezone.utc)
                                    if (primary_pdf or raw.documents_checked) else None),
                    status=Status.EXPIRED if is_expired else Status.ACTIVE,
                    source_website=raw.source_website,
                ))
                saved += 1
                # This is the number operators expect to reconcile with the
                # New Today dashboard card. ``saved`` also includes archived
                # closed calls and rows held for deadline/classification review;
                # those are useful database records but are not live leads.
                if (
                    not is_expired
                    and deadline is not None
                    and deadline >= today
                    and d_state is not DeadlineState.UNKNOWN
                    and (vertical_tags or non_cms_brands or hierarchy.archetypes)
                ):
                    new_live += 1
                # Counted HERE, not where the state is computed. A row rejected
                # by the scope check or the opportunity gate never reaches the
                # database, and reporting it as "stored as unassessed" sends
                # someone looking for rows that were never written. The same
                # applies to the undated tallies: every one of these describes
                # what is now IN the database.
                if deadline is None:
                    undated += 1
                    rolling_rows += 1 if rolling else 0
                if d_state is DeadlineState.UNKNOWN:
                    unassessed += 1
        if expired_samples:
            self._log(f"  ↳ expired examples: {'; '.join(expired_samples)}")
        if undated:
            # Visible on purpose. "Rolling" is a claim the source made; "no date
            # found" is our parser failing. Reporting one number for both is how
            # the permanent-Ongoing bug stayed invisible for so long — the fix is
            # only trustworthy if the split can be watched.
            self._log(
                f"  ↳ {undated} undated row(s) stored: {rolling_rows} where the "
                f"source states no closing date (shown as live, retired after "
                f"{settings.ongoing_max_age_days} days unseen), "
                f"{undated - rolling_rows} where we could not read one"
            )
        if unassessed:
            # Said out loud because these rows are stored ACTIVE but are NOT
            # actionable, so they appear in no dashboard view until the review
            # queue exists. A number in the run log is the only thing standing
            # between "held for review" and "silently lost".
            self._log(
                f"  ↳ {unassessed} row(s) stored as UNASSESSED — a closing date "
                f"could not be determined. They are held for review, not shown "
                f"as live and not archived."
            )
        if dated_late:
            # The only place this is visible. A run that repairs or refreshes
            # rows reports "0 new saved" exactly like a run that changes none,
            # so log deadline corrections as well as newly filled dates.
            self._log(
                f"  ↳ {dated_late} stored row deadline(s) added or corrected "
                f"from an explicit source date"
            )
        if out_of_scope:
            # Counted separately from the prose gate. "the source says this is
            # a contract award" and "this does not read like an opportunity"
            # are different rejections, and merging them would hide a scraper
            # whose source vocabulary has changed.
            self._log(
                f"  ↳ {out_of_scope} row(s) rejected by the source's own type "
                f"or status fields, before any title was read"
            )
        return saved, new_live, expired, dupes, spam, rejected

    # ------------------------------------------------------------- reporting
    def snapshot(self) -> dict[str, Any]:
        elapsed = time.monotonic() - self.started_at if self.started_at else 0
        pages = sum(p["pages"] for p in self.progress.values())
        done = [p for p in self.progress.values() if p["status"] in {"completed", "failed", "stopped"}]
        pct = round(100 * len(done) / len(self.progress), 1) if self.progress else 0.0
        rate = pages / elapsed if elapsed > 0 and pages else 0
        eta = round((pages / rate) * (100 - pct) / max(pct, 1)) if rate and pct else None
        return {
            "state": self.state,
            "progress_percent": pct if self.state != "idle" or done else 0,
            "elapsed_seconds": round(elapsed),
            "eta_seconds": eta,
            "sources": self.progress,
            "logs": list(self.logs)[-100:],
        }

    def _count_off_vertical(self, source_website: str) -> None:
        """Attribute a vertical-filtered (dropped) listing to its source's counters."""
        for prog in self.progress.values():
            if prog["display_name"] == source_website:
                prog["off_vertical"] = prog.get("off_vertical", 0) + 1
                return

    @staticmethod
    def _least_recent_first(scrapers: list) -> list:
        """Order sources by their last completed run, never-completed first."""
        try:
            with session_scope() as s:
                rows = s.execute(
                    select(ScrapeRun.source_key, ScrapeRun.finished_at)
                    .where(ScrapeRun.status == "completed",
                           ScrapeRun.finished_at.is_not(None))
                ).all()
        except Exception:                                       # noqa: BLE001
            log.exception("could not read run history — keeping registry order")
            return list(scrapers)
        last: dict[str, datetime] = {}
        for key, finished in rows:
            if key and (key not in last or finished > last[key]):
                last[key] = finished
        floor = datetime.min
        # sorted() is stable, so sources with equal history keep registry order.
        return sorted(scrapers, key=lambda sc: last.get(sc.name, floor))

    def health_report(self, stall_s: float) -> dict:
        """Snapshot for the nightly health check: progress and whether stuck."""
        now = time.monotonic()
        statuses: dict[str, int] = {}
        for p in self.progress.values():
            statuses[p.get("status", "?")] = statuses.get(p.get("status", "?"), 0) + 1
        running = []
        problems = []
        for name, p in self.progress.items():
            if p.get("status") != "running":
                if p.get("status") not in ("completed", "queued"):
                    problems.append({
                        "source": p.get("display_name", name),
                        "status": p.get("status", "unknown"),
                        "detail": self._problem_reason(p),
                    })
            else:
                seen = self.source_activity.get(name, self.started_at or now)
                running.append({"source": p.get("display_name", name),
                                "pages": p.get("pages", 0), "saved": p.get("saved", 0),
                                "idle_min": round((now - seen) / 60, 1)})
        idle_s = now - (self.last_activity or self.started_at or now)
        return {
            "state": self.state,
            "elapsed_min": round((now - (self.started_at or now)) / 60, 1),
            "idle_min": round(idle_s / 60, 1),
            "stalled": self.state == "running" and idle_s >= stall_s,
            "statuses": statuses,
            "total": len(self.progress),
            "saved": sum(p.get("saved", 0) for p in self.progress.values()),
            "running": running,
            "problems": problems,
        }

    _OUTCOME_WORDS = {
        "blocked": "blocked by the site",
        "no_fetch": "the page did not load",
        "parse_zero": "the page loaded but nothing was found on it",
        "structure_changed": "the page layout changed",
        "auth_required": "sign-in needed",
        "session_expired": "the saved sign-in expired",
        "timed_out": "ran out of time",
        "crashed": "error while scraping",
        "cancelled": "stopped",
    }

    @classmethod
    def _problem_reason(cls, p: dict) -> str:
        """Why a source is not 'completed', in words, for the morning report.

        The report used to read p["error"] / p["message"], which nothing
        sets, so every line ended at "failed". The run's real outcome and
        its evidence sentence are in outcome / outcome_message.
        """
        if p.get("stalled"):
            head = (f"stuck: no page finished for "
                    f"{settings.source_stall_minutes} min, so it was ended")
        elif p.get("timed_out"):
            head = "ran out of time (per-source limit)"
        else:
            outcome = str(p.get("outcome") or "")
            head = cls._OUTCOME_WORDS.get(outcome, outcome.replace("_", " "))
        message = " ".join(str(p.get("outcome_message") or "").split())
        if len(message) > 220:
            message = message[:217].rstrip() + "..."
        return ". ".join(part for part in (head, message) if part)

    def _log(self, message: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        self.logs.append(f"{stamp}  {message}")
        log.info(message)

    @staticmethod
    def _last_good_signature(scraper) -> str:
        """The structure signature from this source's last run that produced rows.

        Without it, drift and "found nothing" are indistinguishable — which is
        why STRUCTURE_CHANGED requires a difference against a KNOWN GOOD run,
        not merely a signature that exists. Keyed on source_key so a rename does
        not lose the history.
        """
        try:
            with session_scope() as db:
                row = db.execute(
                    select(ScrapeRun.structure_signature)
                    .where(ScrapeRun.source_key == scraper.name,
                           ScrapeRun.saved > 0,
                           ScrapeRun.structure_signature.is_not(None))
                    .order_by(ScrapeRun.started_at.desc())
                    .limit(1)
                ).scalar()
                return row or ""
        except Exception:                                       # noqa: BLE001
            return ""

    @staticmethod
    def _open_run(source: str, source_key: str = "") -> int:
        with session_scope() as db:
            run = ScrapeRun(
                source_website=source,
                # The registry key, which survives a display-name change. The
                # baseline found 91 distinct display names for 85 sources
                # because renames split each source's history in two, which
                # breaks every "last successful run" and consecutive-failure
                # count keyed on the name.
                source_key=source_key or source,
                started_at=datetime.now(timezone.utc),
                worker_id=run_lock.worker_id(),
                heartbeat_at=datetime.now(timezone.utc),
            )
            db.add(run)
            db.flush()
            return run.id

    @staticmethod
    def _close_run(run_id: int, prog: dict[str, Any],
                   evidence: Evidence | None = None) -> None:
        """Write the terminal record, with a stated reason for whatever happened.

        The old version copied `prog["status"]` and nothing else. `prog["status"]`
        is set to "completed" after the crawl loop, so it meant "the function
        returned" — which is why all 916 runs in the baseline said `completed`
        or `running` and none ever said why a source produced nothing.
        """
        started = None
        with session_scope() as db:
            run = db.get(ScrapeRun, run_id)
            if not run:
                return
            finished = datetime.now(timezone.utc)
            started = run.started_at
            run.finished_at = finished
            run.pages_scraped = evidence.pages_fetched if evidence is not None else prog["pages"]
            run.found = prog["found"]
            run.saved = prog["saved"]
            run.skipped_expired = prog["skipped_expired"]
            run.errors = prog["errors"]
            run.duplicates = prog.get("duplicates", 0)
            run.rejected = prog.get("rejected", 0)
            run.status = prog["status"]
            if started is not None:
                st = started if started.tzinfo else started.replace(tzinfo=timezone.utc)
                run.duration_s = (finished - st).total_seconds()

            if evidence is not None:
                outcome, code, message = classify(evidence)
                run.outcome = outcome.value
                run.error_code = code.value if code else None
                run.error_message = message
                run.first_http_status = evidence.first_http_status
                run.last_http_status = evidence.last_http_status
                run.final_url = (evidence.final_url or "")[:1024] or None
                run.fetch_mode = evidence.fetch_mode or None
                run.attempts = evidence.attempts
                run.structure_signature = evidence.structure_signature or None
                # Say it once, loudly, at the moment it happens — the brief's
                # "log a clear warning immediately when a source returns
                # nothing". Waiting for someone to open the dashboard is how a
                # source stays dead for 127 runs.
                if not outcome.is_healthy:
                    log.warning("[%s] %s — %s | next: %s",
                                run.source_website, outcome.value.upper(),
                                message, outcome.next_action)
                elif outcome is Outcome.CONFIRMED_EMPTY:
                    log.info("[%s] CONFIRMED_EMPTY — %s", run.source_website, message)


manager = ScraperManager()  # module-level singleton, injected into routes
