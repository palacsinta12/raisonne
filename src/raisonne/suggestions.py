"""Suggested decisions (from an LLM or a web search) and how they are applied.

kinds: same_as (this record shows Wikidata item Q..., folded into it by catalog.consolidate),
       keep (its own work, with suggested fields), not_a_work (excluded).

Owner decision 2026-11-14: LLM suggestions are applied automatically. They are flagged
(suggestion["applied"] == "auto", field provenance `llm`) and give status auto_accepted, never
confirmed. A stronger source later replaces an `llm` value; the owner can confirm or undo.
"""
from __future__ import annotations

from urllib.parse import unquote

from . import dates
from .model import Status, Work

KINDS = {"same_as", "keep", "not_a_work"}
FIELDS = {"title_original", "year", "medium", "dimensions_cm", "lender", "copyright_note"}


def describe(s: dict) -> str:
    target = s.get("wikidata_id") or s.get("record")
    return f"{s['kind']}{' ' + target if target else ''}: {s.get('reason', '')}"


def apply(work: Work, s: dict, by: str) -> None:
    """Apply suggestion `s` to `work`. by = "human" (owner accepted) or "llm" (automatic)."""
    if s["kind"] == "same_as":  # {"wikidata_id": Q...} or {"record": id} (folded by findings.apply)
        if s.get("wikidata_id") and work.wikidata_id in (None, s["wikidata_id"]):
            work.set("wikidata_id", s["wikidata_id"], by)
    elif s["kind"] == "not_a_work":
        work.set("excluded", s.get("reason") or "not a catalog work", by)
    else:
        # keep: a later keep undoes an automatic (llm/web) exclusion; a person's exclusion stays
        if work.excluded and work.provenance.get("excluded", {}).get("source") in ("llm", "web"):
            work.set("excluded", None, by)
        for name, value in (s.get("set") or {}).items():
            if name in FIELDS and getattr(work, name) in (None, ""):
                work.set(name, value, by)
        # correct: {"year": value}, a value the decision gives as the right one with its evidence in "reason".
        # It is only kept as an alternative; dates.apply uses it when the fact check finds the year impossible.
        for name, value in (s.get("correct") or {}).items():
            if name == "year" and value != work.year:
                dates.add_alt(work, value, by, via=s.get("via"), reason=s.get("reason"))
        # drop_images: Commons file names that show another work (a list row reusing a sibling painting's photo)
        drop = {f.replace("_", " ").lower() for f in s.get("drop_images") or []}
        if drop:
            def _name(url: str) -> str:
                return unquote(url.rsplit("/", 1)[-1]).replace("_", " ").lower()
            gone = [i for i in work.images if _name(i.url) in drop]
            if gone:
                work.images = [i for i in work.images if i not in gone]
                note = f"Image removed ({by}): it shows another work: {', '.join(_name(i.url) for i in gone)}"
                if note not in work.notes:
                    work.notes.append(note)
    if by != "human" and work.status is not Status.CONFIRMED:
        work.set_status(Status.AUTO_ACCEPTED)


def is_auto_applied(work: Work) -> bool:
    return bool(work.suggestion and work.suggestion.get("applied") == "auto")
