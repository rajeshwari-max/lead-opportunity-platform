"""Which leads come from a whitelisted organisation? Read-only.

    python scripts/whitelist_matches.py              # live leads (dashboard)
    python scripts/whitelist_matches.py --all        # every stored lead
    python scripts/whitelist_matches.py --try "UNDP" --try "Asian Development Bank"

Lists the active whitelisted organisations (Directories -> Whitelist) and, for
each, how many leads are flagged and a few examples. --try shows what WOULD be
flagged for names that are not on the whitelist yet. Changes nothing.
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select                                    # noqa: E402

from app.database.db import session_scope                        # noqa: E402
from app.database.models import Opportunity                      # noqa: E402
from app.services.actionable import strict_actionable_clause     # noqa: E402
from app.services.whitelist import _norm, match, whitelist       # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--all", action="store_true", help="every stored lead, not only live ones")
    ap.add_argument("--try", dest="names", action="append", default=[],
                    help="a name to test without adding it (repeatable)")
    ap.add_argument("--examples", type=int, default=5)
    args = ap.parse_args()
    with session_scope() as db:
        entries = whitelist(db)
        trial = [(f"{n} (not on the whitelist)", [_norm(n)]) for n in args.names if _norm(n)]
        stmt = select(Opportunity.id, Opportunity.title, Opportunity.organization,
                      Opportunity.source_website, Opportunity.deadline)
        if not args.all:
            stmt = stmt.where(strict_actionable_clause())
        rows = db.execute(stmt).all()

    print("Whitelisted organisations (active): "
          + (", ".join(name for name, _ in entries) if entries else "none yet"))
    if not entries and not trial:
        print("Add organisations under Directories -> Whitelist, or test names with --try.")
        return 0
    hits = defaultdict(list)
    for r in rows:
        name = match(entries + trial, r.organization, r.source_website)
        if name:
            hits[name].append(r)
    scope = "live" if not args.all else "stored"
    for name, _ in entries + trial:
        found = hits.get(name, [])
        print(f"\n{name}: {len(found)} {scope} lead(s) flagged")
        for r in found[:args.examples]:
            print(f"   #{r.id} | {r.organization or '-'} | {r.source_website} | "
                  f"closes {r.deadline or 'n/a'} | {r.title[:80]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
