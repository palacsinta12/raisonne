"""Works on Wikimedia Commons that have no Wikidata item.

Walks an artist's works category tree. Files already used by a Wikidata item (its P18 image
or its Commons category) are skipped. What is left becomes a needs_review record:
  * one record per per-work subcategory (e.g. "Terraced Village by Joaquim Mir"),
  * one record per loose file in the tree.
A loose file may show a work that already has a Wikidata item without an image; the
reviewer decides (merge, or mark as a photo of an existing record).
"""
from __future__ import annotations

import re

from ..http import Http
from ..images.commons import API, page_image
from ..model import Status, Work

MAX_DEPTH = 3
# Subcategories that group works (by place, type, subject or year) rather than being one work:
# a plural work type before " by ", e.g. "Self portraits by X", "Paintings of Paris by X",
# "Paintings by X in the Museo ...", "Paintings by X by year". A single work's category is a title,
# often with " - <museum>" ("Portrait of Miquel Utrillo by Santiago Rusiñol - MNAC").
WORK_TYPES = (r"works|artworks|paintings|drawings|prints|posters|portraits|self[- ]portraits|gardens|"
              r"sculptures|photographs|illustrations|caricatures|watercolou?rs|sketches|murals|puppets")
GROUPING = re.compile(rf"^(?!.* - )[^-]*?\b({WORK_TYPES})\b[^-]* by ", re.I)
# Not visual art: an artist's writings are left out of the catalog.
SKIP = re.compile(r"^(Books|Theat(er|re) plays|Plays|Writings|Texts|Literary works|Poems) by ", re.I)


def _members(http: Http, category: str) -> list[dict]:
    out, cont = [], {}
    while True:
        r = http.get_json(API, {
            "action": "query", "generator": "categorymembers", "gcmtitle": category,
            "gcmlimit": "50", "prop": "imageinfo", "iiprop": "url|size|extmetadata|mime",
            "format": "json", **cont,
        })
        pages = r.get("query", {}).get("pages", {})
        out += list(pages.values()) if isinstance(pages, dict) else pages
        if "continue" not in r:
            return out
        cont = {k: v for k, v in r["continue"].items()}


def _meta(page: dict, key: str) -> str | None:
    info = (page.get("imageinfo") or [{}])[0]
    return info.get("extmetadata", {}).get(key, {}).get("value")


def _clean_html(s: str | None) -> str | None:
    if not s:
        return s
    s = " ".join(re.sub(r"<[^>]+>", " ", s).split())
    # Commons {{title}} templates leak QuickStatements markup: 'X title QS:P1476,en:"X"'
    qs = re.search(r'QS:P1476,\w+:"([^"]+)"', s)
    return (qs.group(1) if qs else s) or None


def _year(s: str | None) -> str | None:
    m = re.search(r"\b(1[89]\d\d)\b", s or "")
    return m.group(1) if m else None



def walk(http: Http, root: str) -> tuple[list[dict], dict[str, list[dict]]]:
    """Return (loose files, {work subcategory: files}) under root."""
    loose: list[dict] = []
    per_work: dict[str, list[dict]] = {}
    seen: set[str] = set()

    def visit(cat: str, depth: int, work_cat: str | None):
        if cat in seen or depth > MAX_DEPTH:
            return
        seen.add(cat)
        for p in _members(http, cat):
            if p.get("ns") == 14:
                sub = p["title"]
                if SKIP.match(sub.removeprefix("Category:")):
                    continue
                is_work = work_cat is None and not GROUPING.match(sub.removeprefix("Category:"))
                visit(sub, depth + 1, work_cat or (sub if is_work else None))
            elif p.get("ns") == 6:
                (per_work.setdefault(work_cat, []) if work_cat else loose).append(p)

    visit(root if root.startswith("Category:") else f"Category:{root}", 0, None)
    return loose, per_work


def discover(http: Http, artist: str, root_category: str, wikidata_cands: list[dict],
             collection: str | None = None) -> list[Work]:
    known_files = {f.replace(" ", "_") for c in wikidata_cands for f in c["images"]}
    known_cats = {f"Category:{c['commons_category']}" for c in wikidata_cands if c["commons_category"]}

    def is_known(p):
        return p["title"].removeprefix("File:").replace(" ", "_") in known_files

    loose, per_work = walk(http, root_category)
    records: list[Work] = []

    for cat, files in per_work.items():
        if cat in known_cats or any(is_known(p) for p in files):
            continue
        w = _record(artist, f"commons-cat-{_slug(cat)}", category_title(cat, artist), files[0] if files else None, collection)
        for p in files:
            if img := page_image(p, f"commons category: {cat.removeprefix('Category:')}"):
                w.add_image(img)
        records.append(w)

    for p in loose:
        if is_known(p):
            continue
        w = _record(artist, f"commons-{p['pageid']}", None, p, collection)
        if img := page_image(p, "commons file (not linked from Wikidata)"):
            w.add_image(img)
        records.append(w)
    return records


def _slug(cat: str) -> str:
    s = re.sub(r"[^\w]+", "-", cat.removeprefix("Category:").lower(), flags=re.UNICODE)
    return s.strip("-")[:80]


def category_title(cat: str, artist: str) -> str:
    """'Category:Terraced Village by Joaquim Mir' -> 'Terraced Village'."""
    name = cat.removeprefix("Category:")
    name = re.sub(rf"\s+by\s+{re.escape(artist)}\b.*$", "", name, flags=re.I)
    return name.strip(" -,") or cat.removeprefix("Category:")


def _file_stem(page: dict) -> str:
    name = page["title"].removeprefix("File:")
    return re.sub(r"\.\w+$", "", name).replace("_", " ").strip().lower()


def object_name(page: dict) -> str | None:
    """The file's stated title. Commons fills ObjectName with the file name when the file page
    has no title, so a value equal to the file name is treated as 'no title'."""
    from ..commons_data import clean_title
    name = _clean_html(_meta(page, "ObjectName"))
    if not name or name.replace("_", " ").strip().lower() == _file_stem(page):
        return None
    return clean_title(name)   # without template residue ('X label QS:Lca,"X"')


def file_note(page: dict) -> str:
    """What the reviewer needs to identify a file whose title is unknown."""
    desc = _clean_html(_meta(page, "ImageDescription"))
    name = page["title"].removeprefix("File:")
    return f"Commons file '{name}'" + (f": {desc}" if desc else " (no description)")


def _record(artist: str, rid: str, title: str | None, page: dict | None, collection: str | None = None) -> Work:
    """A Commons-only record. The title is set only when Commons states one (category name or
    the file's ObjectName); a file name is never used as a title. The file name and description
    go into a note instead."""
    from .. import config
    w = Work(id=rid, collections=[collection or config.home(artist)])
    w.set("artist", artist, "commons")
    title = title or (object_name(page) if page else None)
    if title:
        w.set("title_original", title, "commons")
    if page:
        w.notes.append(file_note(page))
        if y := _year(_clean_html(_meta(page, "DateTimeOriginal"))):
            w.set("year", y, "commons")
    w.set_status(Status.NEEDS_REVIEW)
    return w
