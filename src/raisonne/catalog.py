"""Load, merge and save the catalog (data/catalog/, one file per artist). Confirmed records are never
changed by a merge."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from . import dates
from .model import Status, Work

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "data" / "catalog"
WORKS_CSV = ROOT / "data" / "works.csv"

# Strongest first. A merge replaces a value only with one from the same or a stronger source.
SOURCE_RANK = ("human", "csv", "wikidata", "museum", "europeana", "commons", "audio_tour", "web", "llm")


def outranks_or_equals(new_src: str | None, old_src: str | None) -> bool:
    if old_src is None:
        return True
    rank = {s: i for i, s in enumerate(SOURCE_RANK)}
    return rank.get(new_src, len(rank)) <= rank.get(old_src, len(rank))


_MERGE_FIELDS = (
    "artist", "title_de", "title_original", "title_alt", "year", "medium", "dimensions_cm", "lender",
    "exhibited_in", "wikidata_id", "image_note", "copyright_note", "excluded", "description", "subjects", "history",
    "category", "materials", "movements", "genres", "created_in", "wikipedia", "catalogue_numbers",
)


def artist_slug(artist: str | None) -> str:
    """File name (without .json) of an artist's part of the split catalog: 'Émile Bernard' -> 'emile-bernard'."""
    text = unicodedata.normalize("NFKD", artist or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "_unknown"


def _dump(works: list[Work]) -> str:
    return json.dumps({"works": [w.to_dict() for w in sorted(works, key=lambda w: w.id)]},
                      ensure_ascii=False, indent=2) + "\n"


def _write(path: Path, text: str) -> None:
    """Write atomically, and only when the content changed."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def load(path: Path = CATALOG_PATH) -> dict[str, Work]:
    """The catalog: a folder with one file per artist (the default), or a single .json file."""
    path = Path(path)
    files = sorted(path.glob("*.json")) if path.is_dir() else [path] if path.exists() else []
    works: dict[str, Work] = {}
    for f in files:
        for w in json.loads(f.read_text(encoding="utf-8"))["works"]:
            works[w["id"]] = Work.from_dict(w)
    return works


def save(works: dict[str, Work], path: Path = CATALOG_PATH) -> None:
    """Save to a single file when `path` ends in .json, else split by artist into the folder `path`
    (data/catalog/<artist-slug>.json: each file stays far below GitHub's size limits and changes only
    when its artist's records do)."""
    path = Path(path)
    if path.resolve() == WORKS_CSV.resolve():
        raise ValueError("refusing to overwrite works.csv")
    if path.suffix == ".json":
        _write(path, _dump(list(works.values())))
        return
    parts: dict[str, list[Work]] = defaultdict(list)
    for w in works.values():
        parts[artist_slug(w.artist)].append(w)
    path.mkdir(parents=True, exist_ok=True)
    for slug, part in parts.items():
        _write(path / f"{slug}.json", _dump(part))
    for old in path.glob("*.json"):  # an artist with no records left
        if old.stem not in parts:
            old.unlink()


def find(works: dict[str, Work], incoming: Work) -> Work | None:
    if incoming.id in works:
        return works[incoming.id]
    for w in works.values():
        if incoming.id in w.merged_from:
            return w
    if incoming.wikidata_id:
        for w in works.values():
            if w.wikidata_id == incoming.wikidata_id:
                return w
    return None


def merge(works: dict[str, Work], incoming: Work) -> Work:
    """Add or update a record in place and return the stored record."""
    existing = find(works, incoming)
    if existing is None:
        works[incoming.id] = incoming
        return incoming

    # Additive parts are always safe, even on confirmed records (they are only candidates).
    for img in incoming.images:
        existing.add_image(img)
    for link in incoming.links:
        existing.add_link(link)
    existing.notes += [n for n in incoming.notes if n not in existing.notes]
    for c in incoming.collections:
        if c not in existing.collections:
            existing.collections.append(c)
    known = {c.get("wikidata_id") for c in existing.match_candidates}
    existing.match_candidates += [c for c in incoming.match_candidates if c.get("wikidata_id") not in known]

    if existing.status is Status.CONFIRMED:
        return existing

    folded_in = incoming.id in existing.merged_from  # e.g. a duplicate Wikidata item merged earlier
    for name in _MERGE_FIELDS:
        value = getattr(incoming, name)
        if value in (None, [], {}) or folded_in:
            continue  # a duplicate item folded into this record never overwrites it (titles flip otherwise)
        if name == "lender" and existing.lender and \
                {x.strip() for x in value.split(";")} == {x.strip() for x in existing.lender.split(";")}:
            continue  # the same names in another order (SPARQL row order) is no change
        new_src = incoming.provenance.get(name, {}).get("source") or "csv"
        old_src = existing.provenance.get(name, {}).get("source")
        if name == "year":
            if dates.is_rejected(existing, value):
                continue  # a year found impossible and replaced stays out (dates.py)
            if existing.year and new_src != (old_src or "csv") and dates.disagree(value, existing.year):
                # two sources disagree: the losing value is kept as an alternative, never lost
                if outranks_or_equals(new_src, old_src):
                    dates.add_alt(existing, existing.year, old_src or "csv")
                else:
                    dates.add_alt(existing, value, new_src)
        if getattr(existing, name) not in (None, []) and not outranks_or_equals(new_src, old_src):
            continue  # a weaker source never replaces a stronger one
        if name == "year" and new_src == old_src and _less_precise(value, existing.year):
            continue  # "1890" from SPARQL never replaces "1890s" or "1893–1897" from the same source
        existing.set(name, value, new_src)
    # A merge can only send a record to review, never promote it: acceptance comes from
    # match_work() or record creation. Only the record's own source run may do even that.
    if (incoming.id == existing.id and incoming.status is Status.NEEDS_REVIEW
            and not (existing.suggestion and existing.suggestion.get("applied"))):
        existing.set_status(Status.NEEDS_REVIEW)
    return existing


def _less_precise(new: str | None, old: str | None) -> bool:
    """True when `new` is a single year inside `old`'s wider span (a rounded restatement of it)."""
    from .match import parse_years
    n, o = parse_years(new), parse_years(old)
    return bool(n and o and n[0] == n[1] and o[0] != o[1] and o[0] <= n[0] <= o[1])


_PRIORITY = ("bm-", "wd-", "audio-", "eu-", "commons-")


def _rank(w: Work) -> tuple:
    prefix = next((i for i, p in enumerate(_PRIORITY) if w.id.startswith(p)), len(_PRIORITY))
    return (w.status is not Status.CONFIRMED, prefix, w.id)


def consolidate(works: dict[str, Work]) -> list[tuple[str, str]]:
    """Fold records that share a wikidata_id into one. Confirmed records are never removed.

    Returns (removed id, kept id) pairs.
    """
    groups: dict[str, list[Work]] = defaultdict(list)
    for w in works.values():
        if w.wikidata_id:
            groups[w.wikidata_id].append(w)
    folded = []
    for group in groups.values():
        if len(group) < 2:
            continue
        keep, *others = sorted(group, key=_rank)
        # One item is one object: records whose numbers in the same catalogue differ from the item's or from
        # each other's are different works (Monet's Charing Cross Bridge series item once took seven W numbers).
        split = [o for o in others if not numbers_agree(o, keep)
                 or any(p is not o and not numbers_agree(o, p) for p in others)]
        for other in others:
            if other.status is Status.CONFIRMED:
                continue
            if other in split:
                qid = other.wikidata_id
                other.wikidata_id = None
                other.status = Status.NEEDS_REVIEW
                note = (f"Not folded into {qid}: its catalogue numbers differ from that item's or from other "
                        f"records matched to it ({_numbers_text(other)}); different works.")
                if note not in other.notes:
                    other.notes.append(note)
                continue
            fold(works, keep, other)
            folded.append((other.id, keep.id))
    return folded


def numbers_agree(a: Work, b: Work) -> bool:
    """False when both hold numbers in the same catalogue raisonné and share none of them."""
    shared = set(a.catalogue_numbers) & set(b.catalogue_numbers)
    return not any(set(a.catalogue_numbers[c]).isdisjoint(b.catalogue_numbers[c]) for c in shared)


def _numbers_text(w: Work) -> str:
    return ", ".join(f"{c} {n}" for c, ns in w.catalogue_numbers.items() for n in ns) or "none"


def fold(works: dict[str, Work], keep: Work, other: Work) -> None:
    """Merge `other` into `keep` (images, links, notes, collections, empty fields) and remove it."""
    for img in other.images:
        keep.add_image(img)
    for link in other.links:
        keep.add_link(link)
    keep.notes += [n for n in other.notes if n not in keep.notes]
    for c in other.collections:
        if c not in keep.collections:
            keep.collections.append(c)
    if keep.status is not Status.CONFIRMED:
        for name in _MERGE_FIELDS:
            if name == "wikidata_id":
                continue
            if name == "catalogue_numbers":   # numbers from different catalogues add up
                merged = {c: list(ns) for c, ns in keep.catalogue_numbers.items()}
                for c, ns in other.catalogue_numbers.items():
                    merged[c] = merged.get(c, []) + [n for n in ns if n not in merged.get(c, [])]
                if merged != keep.catalogue_numbers:
                    keep.set(name, merged, other.provenance.get(name, {}).get("source", "commons"))
                continue
            if getattr(keep, name) in (None, [], {}) and getattr(other, name) not in (None, [], {}):
                src = other.provenance.get(name, {}).get("source", "commons")
                keep.set(name, getattr(other, name), src)
    keep.merged_from += [other.id, *other.merged_from]
    del works[other.id]


def _richness(w: Work) -> tuple:
    """Higher is kept. A Wikidata record beats a record that was only matched to one."""
    filled = sum(getattr(w, n) not in (None, []) for n in ("title_original", "year", "dimensions_cm", "lender"))
    return (w.status is Status.CONFIRMED, w.id == f"wd-{w.wikidata_id}", len(w.images), filled,
            -int((w.wikidata_id or "Q0")[1:]))


def fold_duplicate_items(works: dict[str, Work], groups: list[dict]) -> list[tuple[str, str]]:
    """One record per object: fold records of duplicate Wikidata items (see
    wikidata_artist.duplicate_groups) into the richest one. Groups with a conflict are left alone,
    and a confirmed record is never removed."""
    folded = []
    for g in groups:
        if g["conflict"]:
            continue
        consolidate(works)  # records matched to the same item are folded into it first
        recs = [w for w in works.values() if w.wikidata_id in g["qids"]]
        if len(recs) < 2:
            continue
        keep, *others = sorted(recs, key=_richness, reverse=True)
        for other in others:
            if other.status is Status.CONFIRMED:
                continue
            note = (f"Merged duplicate Wikidata item {other.wikidata_id} into {keep.wikidata_id}: same inventory "
                    f"number {g['inventory']} in {g['collection']}, no conflicting size or year.")
            keep.notes = [n for n in keep.notes if not n.startswith("Possible duplicate Wikidata item")]
            other.notes = [n for n in other.notes if not n.startswith("Possible duplicate Wikidata item")]
            fold(works, keep, other)
            if note not in keep.notes:
                keep.notes.append(note)
            folded.append((other.id, keep.id))
    return folded


def fold_same_file(works: dict[str, Work]) -> list[tuple[str, str]]:
    """A Commons-only record whose one image is already on exactly one record with a Wikidata
    item shows that work: fold it in."""
    holders: dict[str, list[Work]] = defaultdict(list)  # image url -> records with a Wikidata item showing it
    for o in works.values():
        if o.wikidata_id:
            for url in {i.url for i in o.images}:
                holders[url].append(o)
    folded = []
    for w in list(works.values()):
        if not w.id.startswith("commons-") or w.status is Status.CONFIRMED or w.wikidata_id or len(w.images) != 1:
            continue
        targets = [o for o in holders.get(w.images[0].url, []) if o is not w and o.id in works]
        if len(targets) == 1:
            fold(works, targets[0], w)
            folded.append((w.id, targets[0].id))
    return folded
