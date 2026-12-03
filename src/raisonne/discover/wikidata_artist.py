"""Every work Wikidata attributes to an artist (P170) becomes a catalan-modernisme record.

The record *is* the Wikidata item, so identity is near-certain: status auto_accepted
(the owner spot-checks a sample). Metadata comes from Wikidata with source: wikidata.
"""
from __future__ import annotations

from ..model import Status, Work



def _fmt_num(x: float) -> str:
    return f"{x:g}"


def record_from_candidate(artist: str, cand: dict, collection: str | None = None) -> Work:
    from .. import config
    w = Work(id=f"wd-{cand['wikidata_id']}", collections=[collection or config.home(artist)])
    w.set("artist", artist, "wikidata")
    w.set("wikidata_id", cand["wikidata_id"], "wikidata")
    langs = config.title_langs(w.collections[0])
    title = next((cand["labels"][l] for l in langs if l in cand["labels"]), None)
    if title:
        w.set("title_original", title, "wikidata")
    if cand["years"]:
        ys = cand["years"]
        w.set("year", str(ys[0]) if len(ys) == 1 else f"{ys[0]}/{ys[-1]}", "wikidata")
    if cand["dims_cm"]:
        h, wd = cand["dims_cm"][0]
        w.set("dimensions_cm", f"{_fmt_num(h)} x {_fmt_num(wd)}", "wikidata")
    if cand["collections"]:
        w.set("lender", "; ".join(cand["collections"]), "wikidata")
    if cand.get("catalogue_numbers"):
        w.set("catalogue_numbers", cand["catalogue_numbers"], "wikidata")
    w.set_status(Status.AUTO_ACCEPTED)
    return w


def _dims_conflict(a: dict, b: dict, tol: float = 1.0) -> bool:
    if not a["dims_cm"] or not b["dims_cm"]:
        return False
    return not any(abs(x[0] - y[0]) <= tol and abs(x[1] - y[1]) <= tol for x in a["dims_cm"] for y in b["dims_cm"])


def _years_conflict(a: dict, b: dict) -> bool:
    if not a["years"] or not b["years"]:
        return False
    return not any(abs(x - y) <= 1 for x in a["years"] for y in b["years"])


def duplicate_groups(cands: list[dict]) -> list[dict]:
    """Items that are one object: same inventory number in the same collection, and no conflict
    in dimensions or year where both items state them (a missing value is no conflict).
    Inventory numbers are unique within a museum, so such a group is near-certain."""
    groups: dict[tuple, list[dict]] = {}
    for c in cands:
        for inv in c["inventory"]:
            groups.setdefault((inv, tuple(sorted(c["collections"]))), []).append(c)
    out = []
    for (inv, colls), members in groups.items():
        if len(members) < 2:
            continue
        conflict = any(_dims_conflict(a, b) or _years_conflict(a, b)
                       for i, a in enumerate(members) for b in members[i + 1:])
        out.append({"inventory": inv, "collection": colls[0] if colls else None,
                    "qids": [m["wikidata_id"] for m in members], "conflict": conflict})
    return out


def duplicate_notes(cands: list[dict]) -> dict[str, str]:
    """Wikidata sometimes has two items for one object. Items sharing an inventory number in
    the same collection get a note naming the others, for the reviewer (no automatic merge)."""
    groups: dict[tuple, list[dict]] = {}
    for c in cands:
        for inv in c["inventory"]:
            key = (inv, tuple(sorted(c["collections"])))
            groups.setdefault(key, []).append(c)
    notes: dict[str, str] = {}
    for (inv, _), members in groups.items():
        if len(members) < 2:
            continue
        for c in members:
            others = []
            for o in members:
                if o is c:
                    continue
                img = "has an image" if o["images"] else "no image"
                others.append(f"{o['wikidata_id']} ({img})")
            notes[c["wikidata_id"]] = (f"Possible duplicate Wikidata item: inventory number {inv} is also on "
                                       f"{', '.join(others)}. If they are the same object, exclude the weaker record.")
    return notes
