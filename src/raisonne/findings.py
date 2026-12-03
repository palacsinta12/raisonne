"""Apply data/web_findings.json: things found by searching the web (Claude, in-session).

Each finding cites the page it was read from. Values are stored with source `web` (read on a
cited page), `museum` (read on the holding institution's own page) or `llm` (a suggestion).
A finding that sets a `web` value, or is flagged `needs_review`, sends the record to review;
`museum`, `wikidata` and `llm` values, links and notes alone do not. LLM suggestions are applied
automatically and flagged (see suggestions.py); `llm` values are replaced by any stronger source. Re-applying is idempotent.

Finding shapes:
  {"target": "bm-7" | "wikidata:Q123",  "set": {...}, "links": [...], "notes": [...], "source_url": ...,
   "needs_review": true,   # optional: send the record to review although nothing was set
   "suggest": {"kind": "same_as" | "keep" | "not_a_work", "wikidata_id": ..., "set": {...}, "reason": ...,
               "factcheck_ok": ["after_death", ...]}}   # strong fact checks this decision has weighed
     # a decision for the reviewer to accept or reject in one click (never applied automatically)
  {"new": {"id": "web-...", ...fields}, "links": [...], "notes": [...], "source_url": ...}
"""
from __future__ import annotations

import json
from pathlib import Path

from . import catalog, suggestions
from .model import Status, Work
from .suggestions import is_auto_applied

FINDINGS_PATH = Path(__file__).resolve().parents[2] / "data" / "web_findings.json"
LIST_FIELDS = {"collections", "title_alt"}
# Values read on the holding institution's own page ("museum") or from Wikidata are trusted like
# the API pipeline; "web" (press, blogs, other pages) and "llm" values always go to review.
# "web" values (press, blogs, other pages) send a record to review. LLM values are applied and
# flagged instead (owner decision 2026-11-14): provenance `llm`, never confirmed.
UNVERIFIED = {"web"}
SUGGESTION_KINDS = suggestions.KINDS


def load(path: Path = FINDINGS_PATH) -> list[dict]:
    """data/web_findings.json, each collection's findings (collections/<id>/findings/), and AI results."""
    paths = [Path(path)] if Path(path).exists() else []
    if Path(path) == FINDINGS_PATH:
        from . import config
        paths += config.findings_paths()                                # collections/<id>/findings/*.json
        paths += sorted(FINDINGS_PATH.parent.glob("*/findings_*.json"))  # data/ai/findings_*.json
    out = []
    for p in paths:
        out += json.loads(p.read_text(encoding="utf-8"))["findings"]
    return out


def _resolve(works: dict[str, Work], target: str) -> Work | None:
    if target.startswith("wikidata:"):
        qid = target.split(":", 1)[1]
        return next((w for w in works.values() if w.wikidata_id == qid), None) or next(
            (w for w in works.values() if f"wd-{qid}" in w.merged_from), None)  # a merged duplicate item
    if target in works:
        return works[target]
    return next((w for w in works.values() if target in w.merged_from), None)


def _apply_to(w: Work, f: dict) -> None:
    src = f.get("source", "web")
    url = f["source_url"]
    if w.status is not Status.CONFIRMED:
        for name, value in f.get("set", {}).items():
            if name in LIST_FIELDS:
                merged = list(getattr(w, name)) + [v for v in value if v not in getattr(w, name)]
                w.set(name, merged, src)
            elif getattr(w, name) in (None, ""):
                w.set(name, value, src)
            elif getattr(w, name) != value:
                note = f"{src} source {url} gives {name} = {value!r} (record has {getattr(w, name)!r})"
                if note not in w.notes:
                    w.notes.append(note)
    direct = f.get("target") in (None, w.id) or str(f.get("target", "")).startswith("wikidata:")
    if "suggest" in f and direct and w.status is not Status.CONFIRMED and not (w.excluded and not is_auto_applied(w)):
        s = dict(f["suggest"])
        if s.get("kind") not in SUGGESTION_KINDS:
            raise ValueError(f"unknown suggestion kind {s.get('kind')!r} for {w.id}")
        s = {**s, "source": src, "via": url, "checked_at": f.get("checked_at")}
        if src == "llm":  # owner decision 2026-11-14: apply LLM suggestions automatically, flagged
            s["applied"] = "auto"
            suggestions.apply(w, s, "llm")
        w.suggestion = s
    for link in f.get("links", []):
        w.add_link({"source": src, "via": f"{src}: {url}", **link})
    for note in f.get("notes", []):
        text = f"{note} [{url}]"
        if text not in w.notes:
            w.notes.append(text)
    if w.status is Status.AUTO_ACCEPTED and ((f.get("set") and src in UNVERIFIED) or f.get("needs_review")):
        w.set_status(Status.NEEDS_REVIEW)  # press/web values (or a flagged problem) need a person


def apply(works: dict[str, Work], findings: list[dict]) -> list[str]:
    log = []
    for f in findings:
        if "new" in f:
            spec = dict(f["new"])
            rid = spec.pop("id")
            w = _resolve(works, rid)
            if w is None:
                w = Work(id=rid)
                for name, value in spec.items():
                    if name == "collections":
                        w.collections = list(value)
                    else:
                        w.set(name, value, f.get("source", "web"))
                if f.get("source", "web") not in UNVERIFIED:
                    w.set_status(Status.AUTO_ACCEPTED)  # read on the lender's own page
                works[rid] = w
                log.append(f"new {rid}")
            _apply_to(w, {**f, "set": {}})
        else:
            w = _resolve(works, f["target"])
            if w is None:
                log.append(f"MISSING target {f['target']}")
                continue
            _apply_to(w, f)
            s = w.suggestion or {}
            if s.get("applied") == "auto" and s["kind"] == "same_as" and s.get("record"):
                target = _resolve(works, s["record"])
                if target is not None and target is not w and target.status is not Status.CONFIRMED:
                    w.suggestion = {**s, "applied": "auto"}
                    catalog.fold(works, target, w)  # same object as another record (no Wikidata item)
                    log.append(f"merged {w.id} into {target.id}")
                    continue
            log.append(f"updated {w.id}")
    return log


def gaps(works: dict[str, Work]) -> list[dict]:
    """Records worth a web search: exhibition works first, then by missing image."""
    from .images.tiers import best, tier

    out = []
    for w in works.values():
        b = best(w.images)
        t = tier(b) if b else None
        reasons = []
        if w.exhibited_in and not w.wikidata_id:
            reasons.append("no wikidata match")
        if t is None:
            reasons.append("no image")
        elif t == "basic":
            reasons.append("only basic image")
        if reasons:
            out.append({"id": w.id, "artist": w.artist, "title": w.title_de or w.title_original,
                        "year": w.year, "lender": w.lender, "reasons": reasons,
                        "links": len(w.links), "exhibition": bool(w.exhibited_in)})
    return sorted(out, key=lambda g: (not g["exhibition"], "no image" not in g["reasons"], g["id"]))
