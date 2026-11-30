"""Whitelisted organisations: leads from them are flagged.

An admin adds an organisation under Directories -> Whitelist (stored as a
DirectoryEntry with kind "organisation" and role "whitelist"; other names go
in its "Other names" field, comma-separated). A lead is flagged when its
organisation or its source website names a whitelisted organisation:

  * the whole name, or one of its other names, appears as whole words, so
    "UNDP" matches "UNDP Procurement" and "United Nations Development
    Programme (UNDP)" but not "UNDPX";
  * names shorter than three letters only match exactly, so "EC" never flags
    every organisation containing those letters.

Checked when a lead is shown, so adding or removing an organisation applies to
every stored lead at once. Only "active" whitelist entries count.
"""
from __future__ import annotations

import re

from sqlalchemy import select

from app.database.models import DirectoryEntry

_NORM = re.compile(r"[^0-9a-z]+")


def _norm(text: str) -> str:
    return " ".join(_NORM.sub(" ", (text or "").casefold()).split())


def whitelist(db) -> list[tuple[str, list[str]]]:
    """[(display name, [normalised names to look for])] for active entries."""
    out = []
    for e in db.scalars(select(DirectoryEntry).where(
            DirectoryEntry.kind == "organisation", DirectoryEntry.role == "whitelist",
            DirectoryEntry.status == "active")):
        names = [e.name, *(e.institution or "").split(",")]
        keys = sorted({_norm(n) for n in names if _norm(n)}, key=len, reverse=True)
        if keys:
            out.append((e.name, keys))
    return out


def match(entries: list[tuple[str, list[str]]], *fields: str) -> str | None:
    """The whitelisted organisation these fields name, or None."""
    haystacks = [_norm(f) for f in fields if f]
    if not haystacks:
        return None
    for name, keys in entries:
        for key in keys:
            for hay in haystacks:
                if hay == key:
                    return name
                if len(key.replace(" ", "")) >= 3 and re.search(rf"(?:^| ){re.escape(key)}(?: |$)", hay):
                    return name
    return None


def apply_flags(db, items) -> None:
    """Set whitelisted_by on API rows whose organisation is whitelisted."""
    entries = whitelist(db)
    if not entries:
        return
    for o in items:
        o.whitelisted_by = match(entries, o.organization, o.source_website)
