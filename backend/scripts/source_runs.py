"""Why is a source failing? Its recent runs, in one screen. Read-only.

    python scripts/source_runs.py undp_procurement ungm
    python scripts/source_runs.py ungm --runs 20

For each source key: whether it is held out of scraping (Directories status,
production switch), then its latest runs with start time (IST), duration,
outcome, pages / found / saved, HTTP status, fetch mode and the recorded error.
"stalled" in the error means the 30-minute stuck check ended it. Changes
nothing.
"""
from __future__ import annotations

import argparse
import sys
from datetime import timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select                                    # noqa: E402

import app.scrapers                                              # noqa: E402,F401
from app.database.db import session_scope                        # noqa: E402
from app.database.models import DirectoryEntry, ScrapeRun        # noqa: E402
from app.scrapers.registry import SCRAPER_REGISTRY               # noqa: E402
from app.services.source_manifest import disabled_sources        # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


def _ist(value) -> str:
    if value is None:
        return "-"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(IST).strftime("%d %b %H:%M")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("sources", nargs="+", help="source keys, e.g. undp_procurement ungm")
    ap.add_argument("--runs", type=int, default=10)
    args = ap.parse_args()
    held_out = disabled_sources(args.sources)
    with session_scope() as db:
        for key in args.sources:
            print(f"\n=== {key} ===")
            if key not in SCRAPER_REGISTRY:
                print("  not a registered source key")
                continue
            entries = list(db.scalars(select(DirectoryEntry).where(
                DirectoryEntry.kind == "website", DirectoryEntry.scope == key)))
            status = ", ".join(sorted({e.status for e in entries})) or "no Directories entry"
            print(f"  Directories status: {status}"
                  + ("  <- left out of scraping" if any(e.status in ("paused", "dropped")
                                                         for e in entries) else ""))
            if key in held_out:
                print(f"  Held out of production: {held_out[key].splitlines()[0][:160]}")
            runs = list(db.scalars(select(ScrapeRun).where(ScrapeRun.source_key == key)
                                   .order_by(ScrapeRun.started_at.desc()).limit(args.runs)))
            if not runs:
                print("  no runs recorded")
                continue
            for r in runs:
                dur = f"{(r.duration_s or 0) / 60:.0f} min" if r.duration_s else "-"
                print(f"  {_ist(r.started_at)}  {dur:>7}  {r.status:<10} "
                      f"{(r.outcome or '-'):<22} pages {r.pages_scraped or 0} "
                      f"found {r.found or 0} saved {r.saved or 0} "
                      f"http {r.first_http_status or '-'} {r.fetch_mode or '-'}")
                if r.error_message:
                    print("      " + " ".join(r.error_message.split())[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
