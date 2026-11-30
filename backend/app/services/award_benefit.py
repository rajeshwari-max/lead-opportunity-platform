"""What an Award lead gives: money, a trophy / recognition, or both.

Since 2026-11-30 awards are scraped too, but only awards that give money or
funding reach the dashboard (see is_award_call / keep_award, used by the
scraper's ingest step): an award call whose text states prize money or funding
is stored with category Award; one that offers only a trophy, medal or
certificate, or does not say, is not stored.

Read from the lead's own text (title, summary, eligibility, amount) each time
it is shown, so improving these patterns applies to every stored lead without a
migration. An admin's choice in the brief (stored in LeadMetadata) always wins
over the detected value.

  monetary     prize money is stated (an amount, "cash prize", "prize money")
  recognition  a trophy, medal, certificate, plaque or similar is stated
  both         both are stated
  unknown      the text says neither
"""
from __future__ import annotations

import re

_MONEY = re.compile(
    r"(?:[$€£₹]\s?\d|\b(?:USD|US\$|EUR|GBP|INR|Rs\.?|CHF|AUD|CAD)\s?\d"
    r"|\b\d[\d,.]*\s?(?:lakh|lakhs|crore|crores)\b"
    r"|\b\d[\d,.]*\s?(?:million|thousand)\s+(?:rupees|dollars|euros|pounds)\b"
    r"|\bcash\s+(?:prize|award|reward)s?\b|\bprize\s+(?:money|purse|fund)\b|\bmonetary\s+(?:award|prize|reward)\b"
    r"|\bhonorari(?:um|a)\b|\bprize\s+of\b|\bwinners?\s+(?:will\s+)?receive[s]?\s+(?:a\s+)?(?:grant|cash|funding)\b)",
    re.I)
_MONEY_EXTRA = re.compile(
    r"\b(?:includes?|comes?\s+with|carr(?:y|ies)|worth)\s+(?:a\s+|an\s+)?(?:grant|cash|funding|stipend|purse)\b"
    r"|\bstipends?\b|\bseed\s+funding\b|\bfunding\s+of\b|\bgrant\s+of\b",
    re.I)
_RECOGNITION = re.compile(
    r"\b(?:troph(?:y|ies)|medals?|medallions?|certificates?|plaques?|citations?|mementos?|statuettes?"
    r"|shields?|badges?\s+of\s+honou?r|felicitat\w*|recognition\s+award|award\s+of\s+recognition"
    r"|honorary\s+title)\b",
    re.I)

LABELS = {"monetary": "Money", "recognition": "Trophy / recognition",
          "both": "Money and recognition", "unknown": "Not stated"}


def _snippet(text: str, match: re.Match, width: int = 70) -> str:
    start, end = max(0, match.start() - width), min(len(text), match.end() + width)
    return ("…" if start else "") + " ".join(text[start:end].split()) + ("…" if end < len(text) else "")


def detect(title: str = "", summary: str = "", eligibility: str = "",
           funding_amount: str = "") -> dict[str, str]:
    """{"type": monetary|recognition|both|unknown, "evidence": the words that decided it}."""
    text = " ".join(x for x in (title, summary, eligibility) if x)
    money = _MONEY.search(text) or _MONEY_EXTRA.search(text)
    amount = (funding_amount or "").strip()
    if not money and amount and re.search(r"\d", amount):
        money_evidence = f"Amount: {amount}"
    else:
        money_evidence = _snippet(text, money) if money else ""
    recognition = _RECOGNITION.search(text)
    recognition_evidence = _snippet(text, recognition) if recognition else ""
    if money_evidence and recognition_evidence:
        return {"type": "both", "evidence": f"{money_evidence} | {recognition_evidence}"}
    if money_evidence:
        return {"type": "monetary", "evidence": money_evidence}
    if recognition_evidence:
        return {"type": "recognition", "evidence": recognition_evidence}
    return {"type": "unknown", "evidence": ""}


def apply_admin_choices(db, items) -> None:
    """Overlay an admin's stored choice on Award rows of an API response."""
    from sqlalchemy import select

    from app.database.models import LeadMetadata
    ids = [o.id for o in items if getattr(o, "award_benefit", None) is not None]
    if not ids:
        return
    chosen = {row.opportunity_id: row.award_type for row in db.scalars(
        select(LeadMetadata).where(LeadMetadata.opportunity_id.in_(ids),
                                   LeadMetadata.award_type != "unknown"))}
    for o in items:
        if o.id in chosen:
            o.award_benefit, o.award_benefit_source = chosen[o.id], "admin"


# ------------------------------------------------------------ scraping awards

_AWARD_WORDS = re.compile(r"\b(?:awards?|prizes?)\b", re.I)
# A title that is a funding call, a procurement notice or a decision already
# taken stays with the normal classifier, even if it says "award".
_NOT_AN_AWARD_CALL = re.compile(
    r"\b(?:grants?|call\s+for\s+(?:proposals?|applications?|concepts?)|rfps?|rfqs?|rfis?|tenders?"
    r"|eoi|expressions?\s+of\s+interest|request\s+for|invitation\s+to\s+bid|bids?|fellowships?"
    r"|scholarships?|contract\s+award|award\s+of\s+contract|award\s+notice|notice\s+of\s+award"
    r"|awarded|winners?\s+announced)\b",
    re.I)


def is_award_call(title: str) -> bool:
    """An open award or prize people apply for (as opposed to a grant call or a
    contract award)."""
    t = title or ""
    return bool(_AWARD_WORDS.search(t)) and not _NOT_AN_AWARD_CALL.search(t)


def keep_award(title: str, summary: str = "", eligibility: str = "",
               funding_amount: str = "") -> bool:
    """True when the award gives money or funding (alone or with a trophy)."""
    return detect(title, summary, eligibility, funding_amount)["type"] in ("monetary", "both")


def dashboard_categories() -> list[str]:
    """Categories the dashboard shows and the scraper stores: the configured
    ones, plus Award when awards are switched on. Award is kept out of the
    keyword classifier on purpose: a row becomes an Award only through
    is_award_call + keep_award, so a trophy-only award can never slip in."""
    from app.core.config import settings
    cats = list(settings.enabled_categories)
    if settings.award_category_enabled and "Award" not in cats:
        cats.append("Award")
    return cats
