"""How complete an artist is, measured against the catalogues raisonnés the collection file names.

Each artist entry may list `catalogues = [{code, wikidata_id, size?}]`. For every catalogue the
report gives the numbers held (with their records), numbers claimed by two or more records, and,
when the catalogue's `size` is known (its numbers run 1..size), the numbers no record has yet.
Supplement numbers such as "Add. 21" are counted as held but are outside 1..size.
"""
from __future__ import annotations

import re

from .model import Work


def _ranges(nums: list[int]) -> list[str]:
    """[1, 2, 3, 7] -> ["1-3", "7"]: keeps the missing list readable."""
    out, start, prev = [], None, None
    for n in nums:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = n
    if start is not None:
        out.append(str(start) if start == prev else f"{start}-{prev}")
    return out


def build(works: dict[str, Work], artists: dict[str, dict]) -> dict:
    out: dict[str, dict] = {}
    for name, info in sorted(artists.items()):
        cats = info.get("catalogues") or []
        if not cats:
            continue
        mine = [w for w in works.values() if w.artist == name and not w.excluded]
        report = {"records": len(mine), "catalogues": {}}
        numbered = set()
        for c in cats:
            code = c["code"]
            held: dict[str, list[str]] = {}
            for w in mine:
                for n in w.catalogue_numbers.get(code, []):
                    held.setdefault(n, []).append(w.id)
                    numbered.add(w.id)
            entry = {"wikidata_id": c.get("wikidata_id"), "held": len(held),
                     "claimed_twice": {n: ids for n, ids in sorted(held.items()) if len(ids) > 1}}
            if c.get("size"):
                base = {int(m.group(1)) for n in held if (m := re.fullmatch(r"(\d+)[a-z]?", n))}
                missing = [i for i in range(1, int(c["size"]) + 1) if i not in base]
                entry.update(size=int(c["size"]), covered=int(c["size"]) - len(missing),
                             missing_count=len(missing), missing=_ranges(missing))
            report["catalogues"][code] = entry
        report["records_without_number"] = sorted(w.id for w in mine if w.id not in numbered)
        out[name] = report
    return out


def summary(cov: dict) -> list[str]:
    lines = []
    for name, r in cov.items():
        parts = []
        for code, e in r["catalogues"].items():
            s = f"{code} {e['covered']}/{e['size']}" if "size" in e else f"{code} {e['held']} numbers"
            if e["claimed_twice"]:
                s += f" ({len(e['claimed_twice'])} claimed twice)"
            parts.append(s)
        lines.append(f"{name}: {r['records']} records; " + ", ".join(parts)
                     + f"; {len(r['records_without_number'])} records without a number")
    return lines
