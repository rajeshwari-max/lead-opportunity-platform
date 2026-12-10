"""Run the weekly check of sources not giving leads now.

    python scripts/recheck_sources.py                 # all of them, and email it
    python scripts/recheck_sources.py --no-email      # print only
    python scripts/recheck_sources.py --only cjrf --only doen_foundation --no-email
    python scripts/recheck_sources.py --list          # which sources would be checked

Switched-off sources (in the code, or paused/dropped in Directories) are read
again in check-only mode: NOTHING IS SAVED and nothing is changed. Nightly
sources with no new lead in the last week are listed from the run history.
Same as the weekly scheduled job (services/weekly_source_recheck.py).
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database.db import session_scope                       # noqa: E402
from app.services import weekly_source_recheck as wsr           # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", action="append", default=[], help="source key (repeatable)")
    ap.add_argument("--no-email", action="store_true", help="print the report, send nothing")
    ap.add_argument("--list", action="store_true", help="only list the sources, read nothing")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.list:
        with session_scope() as db:
            plan = wsr.sources_to_check(db)
        print(f"Out of the nightly scrape, to be read again ({len(plan['off'])}):")
        for o in plan["off"]:
            print(f"  {o['key']:<40} {o['why'][:90]}")
        print(f"\nIn the nightly scrape, no new lead in {plan['quiet_days']} days "
              f"({len(plan['quiet'])}):")
        for q in plan["quiet"]:
            print(f"  {q['key']:<40} last new lead {q['last_new_lead']}")
        return 0
    report = asyncio.run(wsr.run_weekly_recheck(only=args.only or None,
                                                send=not args.no_email))
    print("\n" + wsr.render_text(report))
    print("\n" + ("Report printed only (--no-email)." if args.no_email
                  else "Report emailed to the alert address."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
