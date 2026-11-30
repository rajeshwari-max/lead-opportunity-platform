"""Awards already on the dashboard that give no money: list them, or archive them.

    python scripts/award_money_check.py                                   # list only
    python scripts/award_money_check.py --apply --backup data/backups/x.db  # archive them

New awards are checked when they are scraped (services/award_benefit.py): an
award or prize is stored only when it gives money or funding. This brings the
leads already stored into line. It looks at live leads that are awards (category
Award, or an award/prize title that the older classifier filed as something
else) and splits them into:

  keeps    the text states prize money or funding
  archive  trophy / medal / certificate only, or no money stated

--apply moves the "archive" group to the archive (status Expired), after
backing up the database. Nothing is deleted. Manually entered leads and
awards an admin marked as Money are never archived.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select                                     # noqa: E402

from app.database.db import session_scope                         # noqa: E402
from app.database.models import (Category, LeadMetadata,          # noqa: E402
                                 Opportunity, Status)
from app.services.actionable import strict_actionable_clause      # noqa: E402
from app.services.award_benefit import detect, is_award_call      # noqa: E402


def split(db):
    confirmed_money = {r.opportunity_id for r in db.scalars(select(LeadMetadata).where(
        LeadMetadata.award_type.in_(["monetary", "both"])))}
    keeps, archive = [], []
    for o in db.scalars(select(Opportunity).where(strict_actionable_clause())):
        is_award = o.category == Category.AWARD or (
            o.category not in (Category.RFP, Category.TENDER) and is_award_call(o.title))
        if not is_award:
            continue
        if o.source_website == "Manual entry" or o.id in confirmed_money:
            keeps.append((o, "entered or confirmed by a person"))
            continue
        found = detect(o.title, o.summary, o.eligibility, o.funding_amount)
        if found["type"] in ("monetary", "both"):
            keeps.append((o, found["evidence"][:90]))
        else:
            archive.append((o, "trophy / recognition only" if found["type"] == "recognition"
                            else "no money stated"))
    return keeps, archive


def _backup(target: str) -> None:
    import sqlite3

    from sqlalchemy.engine import make_url

    from app.core.config import settings
    source = make_url(settings.database_url).database
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite backup: {path}")
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src, sqlite3.connect(path) as dst:
        src.backup(dst)
    print(f"database backup: {path}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="archive awards that give no money")
    ap.add_argument("--backup", default="", help="backup file, required with --apply")
    ap.add_argument("--samples", type=int, default=10)
    args = ap.parse_args()
    if args.apply and not args.backup:
        ap.error("--apply needs --backup <file>")
    if args.apply:
        _backup(args.backup)
    with session_scope() as db:
        keeps, archive = split(db)
        print(f"Live award leads that give money (stay on the dashboard): {len(keeps)}")
        for o, why in keeps[:args.samples]:
            print(f"   #{o.id} | {o.source_website} | {o.title[:70]} | {why}")
        print(f"\nLive award leads with no money stated: {len(archive)}")
        for o, why in archive[:args.samples]:
            print(f"   #{o.id} | {o.source_website} | {o.title[:70]} | {why}")
        if args.apply and archive:
            for o, _ in archive:
                o.status = Status.EXPIRED
            db.commit()
            print(f"\nArchived {len(archive)} award lead(s). Nothing was deleted.")
        elif not args.apply:
            print("\n(list only — re-run with --apply --backup <file> to archive the second group)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
