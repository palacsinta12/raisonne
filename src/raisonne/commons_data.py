"""More from Wikimedia Commons for Commons-only records: structured data and captions (SPEC: Data sources).

    python -m raisonne commons-data   (a step of `update`, after `images`)

Reads each Commons-only record's file entity (MediaInfo, wbgetentities on Commons; cached):
- P6243 "digital representation of" names the Wikidata item the file shows. When that item is already a
  record of the same painter, the Commons record is the same work and is folded into it (near-certain:
  the file states it). When the item is not in the catalog yet, the record gets its wikidata_id.
- The caption (label) becomes the description when the record has none; a date in it like "(26/5/1907)"
  (magazine illustrations) gives the year "published 1907" when the record has no year.
- Titles that carry Commons template residue ('Catalan: X label QS:Lca,"X"') are cleaned.
Confirmed records are never changed. Values are stored with source `commons`.
"""
from __future__ import annotations

import re

from . import catalog
from .http import Http
from .model import Status, Work

API = "https://commons.wikimedia.org/w/api.php"
LANG_ORDER = ("ca", "es", "en", "fr", "de", "it")
QS_LABEL = re.compile(r'label QS:L(\w+),"([^"]+)"')
LANG_PREFIX = re.compile(r"^(?:Catalan|Spanish|English|French|German|Italian|ca|es|en|fr|de|it):\s*", re.I)
PUB_DATE = re.compile(r"\((?:\d{1,2}/){1,2}(1[89]\d\d|19\d\d)\)")


def page_id(w: Work) -> str | None:
    m = re.fullmatch(r"commons-(\d+)", w.id)
    return m.group(1) if m else None


def clean_title(title: str | None) -> str | None:
    """'Catalan: La nena label QS:Lca,"La nena"' -> 'La nena' (the label in ca, es, en... order)."""
    if not title or "QS:" not in title and not LANG_PREFIX.match(title):
        return title
    labels = {lang: text for lang, text in QS_LABEL.findall(title)}
    for lang in LANG_ORDER:
        if lang in labels:
            return labels[lang].strip()
    head = QS_LABEL.split(title)[0] if labels else title
    head = re.sub(r"\s*label\s*$", "", head.split(" label QS:")[0]).strip()
    return LANG_PREFIX.sub("", head).strip() or title


def file_entities(http: Http, works: list[Work]) -> dict[str, dict]:
    ids = [f"M{pid}" for w in works if (pid := page_id(w))]
    out = {}
    for i in range(0, len(ids), 50):
        r = http.get_json(API, {"action": "wbgetentities", "ids": "|".join(ids[i:i + 50]), "format": "json"})
        out.update(r.get("entities", {}))
    return out


def _items(entity: dict, prop: str) -> list[str]:
    st = entity.get("statements")
    if not isinstance(st, dict):
        return []
    return [s["mainsnak"]["datavalue"]["value"]["id"] for s in st.get(prop, [])
            if s.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id")]


def _caption(entity: dict) -> str | None:
    labels = entity.get("labels") or {}
    for lang in LANG_ORDER:
        if lang in labels:
            return labels[lang]["value"].strip()
    return next((v["value"].strip() for v in labels.values()), None)


def apply(works: dict[str, Work], entities: dict[str, dict]) -> dict[str, int]:
    log = {"folded": 0, "linked": 0, "titles": 0, "descriptions": 0, "years": 0}
    by_item = {}
    for w in works.values():
        if w.wikidata_id and not w.excluded:
            by_item.setdefault(w.wikidata_id, []).append(w)
    for w in [w for w in list(works.values()) if page_id(w) and not w.excluded and w.status is not Status.CONFIRMED]:
        e = entities.get(f"M{page_id(w)}", {})
        clean = clean_title(w.title_original)
        if clean != w.title_original:
            w.set("title_original", clean, "commons"); log["titles"] += 1
        cap = _caption(e)
        if cap and not w.description and cap != (w.title_original or ""):
            w.set("description", cap, "commons"); log["descriptions"] += 1
        if cap and not w.year and (m := PUB_DATE.search(cap)):
            w.set("year", f"published {m.group(1)}", "commons"); log["years"] += 1
        reps = _items(e, "P6243")
        if len(reps) != 1:
            continue
        q = reps[0]
        same = [o for o in by_item.get(q, []) if o.artist == w.artist and o is not w]
        if len(same) == 1:
            note = f"Merged: Wikimedia Commons states that file M{page_id(w)} is a digital representation of {q}."
            keep = same[0]
            catalog.fold(works, keep, w)
            if note not in keep.notes:
                keep.notes.append(note)
            log["folded"] += 1
        elif not same and not by_item.get(q) and not w.wikidata_id:
            w.set("wikidata_id", q, "commons")
            w.notes.append(f"Wikidata item from Commons: file M{page_id(w)} is a digital representation of {q}.")
            by_item.setdefault(q, []).append(w)
            log["linked"] += 1
    return log


# The artwork date on a Commons file page: the Artwork template writes it as a hidden QuickStatements marker
# ("date QS:P571,+1880-02-02T00:00:00Z/11"), Wikidata's own syntax, precision included.
QS_DATE = re.compile(r"QS:P571,\+?(\d{4})-(\d{2})-(\d{2})T[\d:]+Z/(\d+)")


def qs_date(text: str | None) -> tuple[str, str | None] | None:
    """('1880', '1880-02-02') from a DateTimeOriginal value: the year text and, at month or day precision,
    the ISO date; ('1880s', None) at decade precision; None when there is no marker or it is vaguer."""
    m = QS_DATE.search(text or "")
    if not m:
        return None
    y, mo, d, prec = m.group(1), m.group(2), m.group(3), int(m.group(4))
    if prec == 8:
        return f"{y[:3]}0s", None
    if prec < 8:
        return None
    iso = (f"{y}-{mo}" + (f"-{d}" if prec >= 11 and d != "00" else "")) if prec >= 10 and mo != "00" else None
    return y, iso


def _wants_date(w: Work, life) -> bool:
    from . import dates
    src = w.provenance.get("year", {}).get("source")
    return (not w.year or src in ("web", "llm", "commons", None) or dates.possible(w.year, life) is False) \
        and not (w.date and w.date.get("precision") in ("day", "month"))


def artwork_dates(http: Http, works: dict[str, Work], life_of: dict) -> dict[str, int]:
    """For records whose year is missing, comes from a weak source (web, llm, commons) or is impossible: the
    artwork date on the page of the record's first Commons image. It fills a missing year, refines an agreeing
    one to the day or month, and is kept as an alternative (`year_alt`) when it disagrees (dates.py)."""
    from . import dates
    from .images.commons import IIPROP
    from urllib.parse import unquote
    todo = {}
    for w in works.values():
        if w.excluded or w.status is Status.CONFIRMED or not _wants_date(w, life_of.get(w.artist, (None, None))):
            continue
        img = next((i for i in w.images if i.kind == "commons"), None)
        if img:
            todo.setdefault(unquote(img.url.rsplit("/", 1)[-1]).replace("_", " "), []).append(w)
    log = {"files": len(todo), "filled": 0, "refined": 0, "alternatives": 0}
    names, batches, cur = sorted(todo), [], []
    for n in names:
        if cur and (len(cur) == 50 or sum(len(x) + 6 for x in cur) + len(n) > 3000):
            batches.append(cur)
            cur = []
        cur.append(n)
    batches += [cur] if cur else []
    for batch in batches:
        resp = http.get_json(API, {"action": "query", "titles": "|".join(f"File:{n}" for n in batch),
                                   "prop": "imageinfo", "iiprop": IIPROP, "format": "json"})
        pages = resp.get("query", {}).get("pages", {})
        norm = {x["to"]: x["from"] for x in resp.get("query", {}).get("normalized", [])}
        for p in (pages.values() if isinstance(pages, dict) else pages):
            meta = ((p.get("imageinfo") or [{}])[0]).get("extmetadata", {})
            got = qs_date(meta.get("DateTimeOriginal", {}).get("value"))
            if not got:
                continue
            name = p.get("title", "").removeprefix("File:")
            via = "https://commons.wikimedia.org/wiki/File:" + name.replace(" ", "_")
            for w in todo.get(name, []) + todo.get(norm.get(p.get("title", ""), "").removeprefix("File:"), []):
                year, iso = got
                if not w.year:
                    w.set("year", year, "commons")
                    w.notes.append(f"Year from the Commons file page: {via}")
                    log["filled"] += 1
                elif dates.disagree(year, w.year):
                    log["alternatives"] += dates.add_alt(w, year, "commons", via=via)
                    continue
                if iso and dates.precise(iso, "commons", w):
                    log["refined"] += 1
    return log
