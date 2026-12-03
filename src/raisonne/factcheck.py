"""Fact-checking pass over the catalog (SPEC: Fact checking).

    python -m raisonne check   -> data/factcheck.json, and strong findings sent to needs_review

Rule-based checks that need no network. Each finding has a severity:
- strong: almost certainly wrong (a work dated after its painter's death or before age 8, one Wikidata item or
  image on two painters' records). The record goes to needs_review with a "Fact check:" note; confirmed
  records are never touched, only reported. A decision that lists the check in its suggestion's
  "factcheck_ok" (it has weighed the finding) keeps the note but does not reopen the record.
- check: worth a look, shown in the explorer and the report (sizes that look like unit errors, a place made
  that the title contradicts, an image file named after another painter of the catalog).
Artist-level findings (sources disagreeing about a painter) are listed in the report only.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

from .match import parse_dims, parse_years
from .model import Status, Work, now_iso

PATH = Path(__file__).resolve().parents[2] / "data" / "factcheck.json"
NOTE = "Fact check: "
from .dates import MIN_AGE        # earliest plausible age for a surviving work (shared with dates.py)
MAX_CM, MIN_CM = 600, 2         # outside this, a size is probably a unit error
CHECKS = {
    "after_death": ("strong", "dated after the painter's death"),
    "too_early": ("strong", f"dated before the painter was {MIN_AGE}"),
    "shared_item": ("strong", "the same Wikidata item is on records of different painters"),
    "shared_image": ("strong", "the same image file is on records of different painters"),
    "size": ("check", f"a size over {MAX_CM} cm or under {MIN_CM} cm (unit error?)"),
    "place_vs_title": ("check", "the place made differs from the place the title names"),
    "image_names_other": ("check", "the image file is named after another painter of the catalog"),
    "possible_duplicate": ("check", "another record of the same painter has the same title, year and size "
                           "(prints and posters excluded: copies of one print are separate objects)"),
}


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _surname_keys(name: str) -> list[str]:
    parts = [p for p in re.split(r"\s+", name) if len(p) > 3 and p.lower() not in ("i", "de", "del", "la")]
    return [_plain(p) for p in parts[1:]] or [_plain(name)]


def check_works(works: dict[str, Work], profiles: dict[str, dict], titles: dict | None = None) -> list[dict]:
    live = {k: w for k, w in works.items() if not w.excluded}
    out = []

    def add(w: Work, check: str, msg: str):
        out.append({"id": w.id, "artist": w.artist, "title": w.title_original or w.title_de, "check": check,
                    "severity": CHECKS[check][0], "message": msg, "status": w.status.value})

    life = {}
    for name, p in profiles.items():
        b, d = (int(p[k]) if str(p.get(k) or "").isdigit() else None for k in ("born", "died"))
        life[name] = (b, d)
    for w in live.values():
        r = parse_years(w.year)
        b, d = life.get(w.artist, (None, None))
        if r and d and r[0] > d + 1:
            add(w, "after_death", f"dated {w.year}, but {w.artist} died in {d}")
        elif r and b and r[1] < b + MIN_AGE:
            add(w, "too_early", f"dated {w.year}, but {w.artist} was born in {b}")
        dims = parse_dims(w.dimensions_cm)
        if dims and (max(dims) > MAX_CM or min(dims) < MIN_CM):
            add(w, "size", f"size {w.dimensions_cm} cm")
        t = (titles or {}).get(w.id)
        if t and w.created_in and t["name"].casefold() not in w.created_in.casefold() \
                and w.created_in.casefold() not in t["name"].casefold():
            add(w, "place_vs_title", f"made in {w.created_in} (Wikidata), but the title names {t['name']}")
    # one item or image, two painters
    by_item, by_file = defaultdict(list), defaultdict(list)
    for w in live.values():
        if w.wikidata_id:
            by_item[w.wikidata_id].append(w)
        for i in w.images:
            if i.kind == "commons":
                by_file[i.url.rsplit("/", 1)[-1]].append(w)
    for key, group, check in [(k, g, "shared_item") for k, g in by_item.items()] + \
                              [(k, g, "shared_image") for k, g in by_file.items()]:
        if len({w.artist for w in group}) > 1:
            for w in group:
                others = sorted({x.artist for x in group if x.artist != w.artist})
                add(w, check, f"{key} is also on {', '.join(others)}'s record")
    # the same work twice: same painter, title, overlapping years and sizes within 1.5 cm (not prints)
    from .site import kind as work_kind
    by_title = defaultdict(list)
    for w in live.values():
        t = re.sub(r"\s+", " ", re.sub(r"\(.*?\)|[^\w ]", "", _plain(w.title_original or w.title_de or ""))).strip()
        if len(t) > 4 and work_kind(w) not in ("print", "poster"):
            by_title[(w.artist, t)].append(w)
    for group in by_title.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                ya, yb = parse_years(a.year), parse_years(b.year)
                da, db = parse_dims(a.dimensions_cm), parse_dims(b.dimensions_cm)
                both_items = a.wikidata_id and b.wikidata_id and a.wikidata_id != b.wikidata_id
                if both_items and (a.title_original or "") != (b.title_original or ""):
                    continue   # two Wikidata items told apart by their full titles (inventory numbers)
                ha, hb = ((x.lender or "").split(";")[0].strip() for x in (a, b))
                if ha and hb and ha != hb:
                    continue   # held by two different institutions: versions, not duplicates (Dr Gachet)
                shared = set(a.catalogue_numbers) & set(b.catalogue_numbers)
                if any(set(a.catalogue_numbers[c]).isdisjoint(b.catalogue_numbers[c]) for c in shared):
                    continue   # different numbers in a catalogue raisonné (Van Gogh's JH 722, JH 724): two works
                if ya and yb and da and db and ya[0] <= yb[1] and yb[0] <= ya[1]                         and all(abs(x - y) <= 1.5 for x, y in zip(sorted(da), sorted(db))):
                    add(a, "possible_duplicate", f"possibly the same work as {b.id} (same title, year and size)")
                    add(b, "possible_duplicate", f"possibly the same work as {a.id} (same title, year and size)")
    # image file names that credit another painter
    keys = {name: _surname_keys(name) for name in profiles}
    for w in live.values():
        mine = keys.get(w.artist, [])
        for i in w.images:
            if i.kind != "commons":
                continue
            f = _plain(unquote(i.url.rsplit("/", 1)[-1]).replace("_", " "))
            title = _plain(" ".join(x for x in (w.title_original, w.title_de) if x))
            if any(k in f for k in mine):
                continue
            hit = next((n for n, ks in keys.items() if n != w.artist and ks and all(k in f for k in ks[-1:])
                        and len(ks[-1]) > 4), None)
            if hit and not all(k in title for k in keys[hit][-1:]):   # a portrait OF that painter is fine
                add(w, "image_names_other", f"image file {unquote(i.url.rsplit('/', 1)[-1])} names {hit}")
                break
    return out


def _km(a, b) -> float:
    import math
    r = math.pi / 180
    return math.hypot((b[1] - a[1]) * r * math.cos((a[0] + b[0]) * r / 2), (b[0] - a[0]) * r) * 6371


def check_artists(profiles: dict[str, dict], wiki_leads: dict[str, dict[str, str]],
                  claims: dict[str, dict] | None = None) -> list[dict]:
    """Sources that disagree about a painter: Wikidata years vs the years in Wikipedia's lead sentence,
    and painters Wikidata gives two birthplaces or death places."""
    out = []
    for name, p in profiles.items():
        for lang, lead in (wiki_leads.get(name) or {}).items():
            m = re.search(r"\(([^)]*?\d{4}[^)]*?)\)", lead or "")
            years = [int(y) for y in re.findall(r"\b(1[5-9]\d\d|20\d\d)\b", m.group(1))] if m else []
            if len(years) >= 2:
                for k, y in (("born", years[0]), ("died", years[-1])):
                    if str(p.get(k) or "").isdigit() and int(p[k]) != y:
                        out.append({"artist": name, "field": k, "message":
                                    f"Wikidata says {k} {p[k]}, Wikipedia ({lang}) says {y}"})
        for kind, places in ((claims or {}).get(name) or {}).items():
            pts = [p for p in places if isinstance(p, tuple)]
            if pts and max(_km(x[1:], y[1:]) for x in pts for y in pts) <= 30:
                continue   # a place and a place inside it (a town and a house in it)
            places = [p[0] if isinstance(p, tuple) else p for p in places]
            if len(places) > 1:
                out.append({"artist": name, "field": kind, "message":
                            f"Wikidata lists {len(places)} places of {kind}: {', '.join(places)}"})
    return out


def apply(works: dict[str, Work], findings: list[dict]) -> int:
    """Strong findings: a note on the record and needs_review (never for confirmed records)."""
    by_id = defaultdict(list)
    for f in findings:
        by_id[f["id"]].append(f)
    changed = 0
    for wid, fs in by_id.items():
        w = works[wid]
        # A decision that has already weighed a strong finding lists its check in "factcheck_ok"
        # (e.g. a kept record whose source dates it after the painter's death): noted, not reopened.
        s = w.suggestion or {}
        seen = set(s.get("factcheck_ok", [])) if s.get("applied") in ("auto", "human") else set()
        strong = [f for f in fs if f["severity"] == "strong" and f["check"] not in seen]
        notes = [n for n in w.notes if not n.startswith(NOTE)]
        notes += [NOTE + f["message"] for f in fs]
        if notes != w.notes:
            w.notes = notes
            changed += 1
        if strong and w.status is Status.AUTO_ACCEPTED:
            w.set_status(Status.NEEDS_REVIEW)
    for w in works.values():   # findings that no longer hold leave no stale note
        if wid_notes := [n for n in w.notes if n.startswith(NOTE)]:
            if w.id not in by_id:
                w.notes = [n for n in w.notes if n not in wid_notes]
                changed += 1
    return changed


def save(findings: list[dict], artists: list[dict], extra: list[dict], path: Path = PATH) -> None:
    payload = {"_note": "Generated by `python -m raisonne check`. Strong findings put the record in needs_review "
                        "with a 'Fact check:' note; 'check' findings are only reported. `sources` lists "
                        "disagreements found by reading sources, with where they were read.",
               "generated": now_iso(), "checks": {k: {"severity": s, "means": m} for k, (s, m) in CHECKS.items()},
               "works": findings, "artists": artists, "sources": extra}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path: Path = PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"works": [], "artists": [], "sources": []}
