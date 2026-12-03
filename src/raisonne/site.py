"""Build the explorer: a private, static site over the catalog (SPEC: Viewer and annotation).

    python -m raisonne site   ->  site/index.html (open it in a browser; no server needed)

    python -m raisonne site --public  ->  site-public/ (the publishable edition)

Images are never copied: thumbnails and zoom images load from the source (Wikimedia Commons,
or the image a Europeana record points to). The page shows each image's license, author and source.
Both editions are built by the same code from the same catalog. The private one (site/) shows everything
and is never published; the public one withholds images of works still under copyright, leaves out
internal notes, and adds a credits page and a notice (SPEC: Public edition).
"""
from __future__ import annotations

import json
import re
import datetime
import html
import shutil
from pathlib import Path
from urllib.parse import quote

from . import catalog, enrich
from . import dates
from .match import parse_years
from .model import Image, Work
from .images.tiers import tier

TEMPLATE = Path(__file__).with_name("explorer")
OUT = catalog.ROOT / "site"
PUBLIC_OUT = catalog.ROOT / "site-public"
COPYRIGHT_YEARS = 80   # Spain, authors who died before 1987: life + 80 years (the longest term that applies here)
PUBLIC_CONTACT = "https://github.com/palacsinta12/raisonne/issues"  # corrections and takedown requests (public edition)
THUMB_WIDTH = 500
ZOOM_MAX = 3840  # Commons renders thumbnails up to this width; larger originals (often TIFF) load slowly
BROWSER_EXT = {"jpg", "jpeg", "png", "webp", "gif"}
ARTIST_COLORS = ["#c2410c", "#0f766e", "#7c3aed", "#b45309", "#be123c", "#1d4ed8"]


def _commons_file(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def thumb_url(img: Image, width: int = THUMB_WIDTH) -> str:
    if img.kind == "commons":
        return f"https://commons.wikimedia.org/wiki/Special:FilePath/{_commons_file(img.url)}?width={width}"
    if img.kind == "europeana":
        return f"https://api.europeana.eu/thumbnail/v2/url.json?uri={quote(img.url, safe='')}&type=IMAGE&size=w400"
    return img.url


def zoom_url(img: Image) -> str:
    if img.kind != "commons":
        return img.url
    ext = img.url.rsplit(".", 1)[-1].lower()
    if ext in BROWSER_EXT and (img.width_px or 0) <= ZOOM_MAX:
        return img.url
    width = min(img.width_px or ZOOM_MAX, ZOOM_MAX)
    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{_commons_file(img.url)}?width={width}"


MAX_VERSIONS = 12  # images of one work offered in the viewer's version strip


def display_images(w: Work) -> list[Image]:
    """Every image a browser can show (Commons or Europeana, known size), largest first; the viewer lets
    the user switch between them (SPEC: Viewer and annotation, image versions)."""
    usable = [i for i in w.images if i.kind in ("commons", "europeana") and i.width_px and i.height_px]
    return sorted(usable, key=lambda i: -max(i.width_px, i.height_px))[:MAX_VERSIONS]


def display_image(w: Work) -> Image | None:
    """The default image: the largest one a browser can show."""
    return next(iter(display_images(w)), None)


def image_credit(img: Image) -> str | None:
    """The credit line as the source states it; Europeana images stored earlier keep the provider in `via`."""
    if img.credit:
        return img.credit
    m = re.fullmatch(r"europeana \((.+)\)", img.via or "")
    return m.group(1) if m and m.group(1) not in ("unknown provider", "size unknown") else None


UPLOAD = re.compile(r"(https://upload\.wikimedia\.org/wikipedia/commons)/(\w/\w\w)/([^/?]+)$")


def download_urls(img: Image) -> dict:
    """What the viewer's download button offers (SPEC: Download): `o`, the original file at its source, and
    for a TIFF on Commons `dl`, a JPEG rendering of it (`dlw` px wide). The JPEG is addressed on the upload
    server directly: Special:FilePath answers with a redirect, which a browser's fetch may refuse to follow."""
    out = {"o": img.url}
    ext = img.url.rsplit(".", 1)[-1].lower()
    if img.kind == "commons" and ext in ("tif", "tiff") and (m := UPLOAD.match(img.url)):
        w = min(img.width_px or ZOOM_MAX, ZOOM_MAX)
        out["dl"] = f"{m.group(1)}/thumb/{m.group(2)}/{m.group(3)}/lossy-page1-{w}px-{m.group(3)}.jpg"
        out["dlw"] = w
    return out


def image_entry(img: Image) -> dict:
    e = {
        "th": thumb_url(img), "z": zoom_url(img), "w": img.width_px, "h": img.height_px,
        "kind": img.kind, "tier": tier(img), "lic": img.license_text, "licu": img.license_url,
        "src": img.source_page or img.url, **download_urls(img),
    }
    if img.author:
        e["au"] = img.author
    if credit := image_credit(img):
        e["credit"] = credit
    return e


def copyright_hold(w: Work, profiles: dict[str, dict], year: int | None = None) -> dict | None:
    """Why the public edition may not show this work's images, or None when it may (SPEC: Public edition).
    A copyright note from a source, an unknown death year, or a death less than COPYRIGHT_YEARS ago
    (protection runs to the end of the year death + COPYRIGHT_YEARS) keeps the images out."""
    if w.copyright_note:
        return {"why": "note", "note": w.copyright_note}
    died = str(profiles.get(w.artist or "", {}).get("died") or "")
    if not died.isdigit():
        return {"why": "unknown"}
    until = int(died) + COPYRIGHT_YEARS
    if (year or datetime.date.today().year) <= until:
        return {"why": "term", "until": until}
    return None


def make_public(e: dict, w: Work, profiles: dict[str, dict]) -> dict | None:
    """Turn a private entry into its public form: no internal notes, no images of protected works.
    Returns the hold when images were withheld."""
    e.pop("chk", None)
    e["notes"] = []
    hold = copyright_hold(w, profiles)
    if hold and "img" in e:
        e.pop("img")
        e.pop("imgs", None)
        e["held"] = hold
        return hold
    return None


MAX_SPAN = 10   # a date wider than this ("20th century") is too vague to place on a timeline


def _year(w: Work) -> int | None:
    """The year a work is filed under (timeline, filters, journeys): the start of its date, or None when
    the date is wider than MAX_SPAN years; the date text itself is always shown."""
    r = parse_years(w.year)
    return r[0] if r and r[1] - r[0] <= MAX_SPAN else None


LABEL_NOISE = re.compile(r"\s*\((?:Museu|Museo|Museum)[^)]*\binv\b[^)]*\)\s*$|\s+inv\s+[\w-]+\s*$", re.I)


def _title(w: Work) -> str:
    """Display title; Wikidata labels sometimes carry '(Museu ..., inv 0123-D)' to tell items apart."""
    return LABEL_NOISE.sub("", w.title_original or w.title_de or "") or "Untitled"


KINDS = (("poster", ("poster", "cartell", "cartel", "affiche")),
         ("print", ("print", "lithograph", "litograf", "etching", "engraving", "gravat", "grabado")),
         ("drawing", ("drawing", "dibuix", "dibujo", "sketch", "study", "carbonet", "charcoal", "pencil", "llapis",
                      "lápiz", "pastel", "watercolo", "aquarel", "acuarela", "ink", "tinta")),
         ("painting", ("painting", "pintura", "quadre", "oil", "oli", "óleo", "tempera", "canvas", "llenç", "lienzo")))


def kind(w: Work) -> str:
    """painting / drawing / poster / print / illustration / other: from the Wikidata category, else from the
    medium. 'illustration' (medium "magazine illustration", e.g. Gosé's drawings for Simplicissimus) is hidden
    in the explorer unless chosen in the kind filter (owner, 2026-11-29)."""
    if "magazine illustration" in (w.medium or "").lower():
        return "illustration"
    for text in (" ".join(w.category), " ".join(w.materials), w.medium or "", w.title_original or ""):
        t = text.lower()
        for name, words in KINDS:
            if any(re.search(r"\b" + re.escape(word), t) for word in words):
                return name
    if w.id.startswith("bc-"):  # the Biblioteca de Catalunya inventory lists paintings ("quadres")
        return "painting"
    return "other"


def _history(w: Work) -> list[dict]:
    """The museum often appears as owner (with a date) and as collection: show it once, dated."""
    dated = {h["label"] for h in w.history if h["kind"] == "owner" and (h.get("start") or h.get("end"))}
    return [h for h in w.history if not (h["kind"] == "collection" and h["label"] in dated)]


PLACES_PATH = catalog.ROOT / "data" / "places.json"
INVENTORY_SECTION = re.compile(r"section ([^,;.]+(?:\([^)]*\))?)")


def load_place_data(path: Path = PLACES_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"places": []}


def load_places(path: Path = PLACES_PATH) -> list[dict]:
    return load_place_data(path)["places"]


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("’", "'")).strip().casefold()


def place_lookup(places: list[dict]) -> dict[tuple[str, str], dict]:
    """(kind, normalized name or alias) -> place; kind is 'place' (where made) or 'holder'."""
    return {(p["kind"], _norm(n)): p for p in places for n in [p["name"], *p.get("aliases", [])]}


def made_in(w: Work, titles: dict | None = None, depicted: dict | None = None) -> tuple[str | None, str | None]:
    """(where the work was made, how we know): Wikidata's created_in, else the Biblioteca de Catalunya
    inventory section, else a place named in the title, else a place the work depicts (data/places.json
    `titles`, `depicted`)."""
    if w.created_in:
        return w.created_in, None
    if w.id.startswith("bc-") and w.notes:
        m = INVENTORY_SECTION.search(w.notes[0])
        if m:
            return m.group(1).strip(), "inventory"
    t = (titles or {}).get(w.id)
    if t:
        return t["name"], "title"
    d = (depicted or {}).get(w.id)
    return (d["name"], "depicted") if d else (None, None)


def holder_info(w: Work) -> tuple[str | None, str | None, str | None]:
    """(current holder, its Wikidata id if known, former holder text). `lender` lists Wikidata's collections,
    past ones included: when the history dates every mention of the lender as ended ("Stadel Museum
    1912-1937"), the current holder is the history's collection without an end date, if there is one."""
    names = [x.strip() for x in (w.lender or "").split(";") if x.strip()]
    if not names:
        return None, None, None
    hits = [h for h in w.history if h["label"] in names and h["kind"] in ("collection", "owner")]
    if not hits or not all(h.get("end") for h in hits):
        return names[0], None, None
    former = f"{names[0]} (until {max(h['end'] for h in hits)})"
    current = [h for h in w.history if h["kind"] == "collection" and not h.get("end") and h["label"] not in names]
    return (current[0]["label"], current[0].get("wikidata_id"), former) if current else (None, None, former)


def holder(w: Work) -> str | None:
    return holder_info(w)[0]


def work_entry(w: Work, artist_index: dict[str, int], places: dict | None = None,
               used: dict[str, int] | None = None, titles: dict | None = None,
               depicted: dict | None = None) -> dict:
    imgs = display_images(w)
    llm_fields = sorted(k for k, p in w.provenance.items() if p.get("source") == "llm")
    links = [{"url": l["url"], "kind": l.get("kind", "page")} for l in w.links]
    if w.wikidata_id:
        links.append({"url": f"https://www.wikidata.org/wiki/{w.wikidata_id}", "kind": "wikidata"})
    e = {
        "id": w.id, "a": artist_index.get(w.artist, -1), "t": _title(w), "y": dates.display(w.year, w.date), "yr": _year(w),
        "m": w.medium, "d": w.dimensions_cm, "l": holder(w), "lf": holder_info(w)[2],
        "desc": w.description, "subj": w.subjects, "hist": _history(w), "links": links,
        "notes": [n for n in w.notes if not n.startswith("Possible duplicate")],
        "status": w.status.value, "llm": llm_fields, "cr": w.copyright_note, "k": kind(w),
        "cat": w.category, "mat": w.materials, "mov": w.movements, "gen": w.genres, "place": w.created_in,
        "wp": w.wikipedia,
        "flag": bool((w.suggestion or {}).get("applied")) or bool(llm_fields),
    }
    if w.title_alt:   # titles in other languages: searched, and the first few shown as "Also known as"
        e["alt"] = w.title_alt
    checks = [n[len("Fact check: "):] for n in w.notes if n.startswith("Fact check: ")]
    if checks:
        e["chk"] = checks
        e["notes"] = [n for n in e["notes"] if not n.startswith("Fact check: ")]
    if places is not None and used is not None:  # map positions: index into the data's place list
        made, how = made_in(w, titles, depicted)
        for key, kind_, name in (("pm", "place", made), ("ph", "holder", holder(w))):
            p = places.get((kind_, _norm(name))) if name else None
            if p:
                e[key] = used.setdefault(p["id"], len(used))
        if "pm" in e and how:
            e["pms"] = how
    if imgs:
        e["img"] = image_entry(imgs[0])
        if len(imgs) > 1:   # all versions, the default first; the viewer switches between them
            e["imgs"] = [e["img"]] + [image_entry(i) for i in imgs[1:]]
    return e


def _artist_entry(name: str, prof: dict, color: str, works: list[dict]) -> dict:
    years = [w["yr"] for w in works if w["yr"]]
    img = prof.get("image_file")
    return {
        "name": name, "color": color, "label": prof.get("label") or name,
        "description": prof.get("description"), "born": prof.get("born"), "died": prof.get("died"),
        "born_in": prof.get("born_in"), "died_in": prof.get("died_in"), "movements": prof.get("movements", []),
        "portrait": f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(img.replace(' ', '_'))}?width=330" if img else None,
        "bio": prof.get("bio"), "wikidata_id": prof.get("wikidata_id"),
        "count": len(works), "with_image": sum(1 for w in works if "img" in w),
        "span": [min(years), max(years)] if years else None,
    }


def build_data(works: dict[str, Work], profiles: dict[str, dict], collection: str | None = None,
               places: list[dict] | None = None, titles: dict | None = None,
               artist_places: dict[str, list[dict]] | None = None, depicted: dict | None = None,
               public: bool = False) -> dict:
    """Explorer data for one collection (default: the first movement collection); `public` builds the
    publishable form (see make_public) and counts what was withheld in `withheld`."""
    from . import config
    cols = config.load_collections()
    col = next((c for c in cols if c.id == collection), None) or next(c for c in cols if c.kind == "movement")
    discovering = {a["name"] for a in col.artists if a.get("discover")}
    live = [w for w in works.values() if not w.excluded and w.artist in discovering]
    present = {w.artist for w in live}
    # The collection's artists whose works are discovered, in order of birth.
    names = sorted((n for n in discovering if n in present),
                   key=lambda n: (profiles.get(n, {}).get("born") or "9999", n))
    index = {n: i for i, n in enumerate(names)}
    lookup, used = place_lookup(places or []), {}
    entries, withheld = [], {}
    for w in live:
        if w.artist not in index:
            continue
        e = work_entry(w, index, lookup, used, titles, depicted)
        if public and (hold := make_public(e, w, profiles)):
            n, until = withheld.get(w.artist, (0, None))
            withheld[w.artist] = (n + 1, hold.get("until") or until)
        entries.append(e)
    artists = [_artist_entry(n, profiles.get(n, {}), ARTIST_COLORS[i % len(ARTIST_COLORS)],
                             [e for e in entries if e["a"] == i]) for i, n in enumerate(names)]
    by_id = {p["id"]: p for p in places or []}
    for a in artists:   # where each painter was born, lived, worked and died (for journeys)
        rows = [r for r in (artist_places or {}).get(a["name"], []) if r["place"] in by_id]
        a["places"] = [{"p": used.setdefault(r["place"], len(used)), "kind": r["kind"], "start": r.get("start"),
                        "end": r.get("end")} for r in rows]
    place_list = [{"id": pid, "n": by_id[pid]["name"], "k": by_id[pid]["kind"], "c": by_id[pid].get("city"),
                   "lat": by_id[pid]["lat"], "lon": by_id[pid]["lon"],
                   "llm": any(v.get("source") == "llm" for v in by_id[pid].get("provenance", {}).values())}
                  for pid in sorted(used, key=used.get)]
    from . import journeys
    place_index = {p["id"]: i for i, p in enumerate(place_list)}
    trips, problems = journeys.build(col.id, entries, artists, place_list, place_index, places or [])
    return {"version": 1, "collection": {"id": col.id, "name": col.name, "title": col.title,
                                         "description": col.description},
            "artists": artists, "works": entries, "places": place_list, "journeys": trips, "problems": problems,
            "withheld": withheld}


def collection_ids(works: dict[str, Work]) -> list[str]:
    """Movement collections that have works of a discovering artist, the default (first) one first."""
    from . import config
    present = {w.artist for w in works.values() if not w.excluded}
    return [c.id for c in config.load_collections()
            if c.kind == "movement" and any(a.get("discover") and a["name"] in present for a in c.artists)]


def _index_entry(data: dict) -> dict:
    by_id = {e["id"]: e for e in data["works"]}
    best = sorted((e for e in data["works"] if e.get("img")),
                  key=lambda e: ({"excellent": 0, "good": 1}.get(e["img"].get("tier"), 2), e["id"]))
    cover = next((by_id[j["cover"]]["img"]["th"] for j in data["journeys"] if j.get("cover") in by_id), None)
    return {"id": data["collection"]["id"], "name": data["collection"]["name"], "title": data["collection"]["title"],
            "works": len(data["works"]), "with_image": sum(1 for e in data["works"] if "img" in e),
            "artists": [a["name"] for a in data["artists"]], "cover": cover or (best[0]["img"]["th"] if best else None)}


def credits_page(datas: list[dict]) -> str:
    """credits.html for the public edition: every image it shows, with author, credit, license and source."""
    e = html.escape
    parts = []
    for d in datas:
        names = [a["name"] for a in d["artists"]]
        rows = []
        for w in sorted(d["works"], key=lambda w: (w["a"], w["t"] or "")):
            for im in w.get("imgs") or ([w["img"]] if "img" in w else []):
                lic = (f'<a href="{e(im["licu"])}">{e(im.get("lic") or im["licu"])}</a>' if im.get("licu")
                       else e(im.get("lic") or "not stated"))
                rows.append(f'<tr><td>{e(w["t"] or "")}</td><td>{e(names[w["a"]])}</td>'
                            f'<td>{e(im.get("au") or "")}</td><td>{e(im.get("credit") or "")}</td><td>{lic}</td>'
                            f'<td><a href="{e(im["src"])}">source</a></td></tr>')
        parts.append(f'<h2>{e(d["collection"]["name"])}</h2><p>{len(rows)} images.</p>'
                     '<table><thead><tr><th>Work</th><th>Artist</th><th>Author (as stated)</th><th>Credit</th>'
                     f'<th>License (as stated)</th><th></th></tr></thead><tbody>{"".join(rows)}</tbody></table>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Image credits</title>'
            '<style>body{font:14px/1.45 system-ui,sans-serif;margin:32px auto;max-width:1200px;padding:0 16px}'
            'table{border-collapse:collapse;width:100%}'
            'td,th{border-bottom:1px solid #ddd;padding:4px 8px;text-align:left;vertical-align:top}'
            'th{position:sticky;top:0;background:#fff}</style></head><body>'
            '<p><a href="index.html">← Back to the explorer</a></p><h1>Image credits</h1>'
            '<p>Every image is shown from its source (Wikimedia Commons or Europeana); nothing is copied. '
            'Authors, credits and licenses are given as the source states them. '
            'Images of works still under copyright are not shown.</p>'
            + "".join(parts) + "</body></html>\n")


def build(out: Path = OUT, public: bool = False) -> dict:
    """One data file per movement collection (data-<id>.js) and an index (collections.js); the page
    loads the collection named in its URL (#col=<id>), the first one by default. `public` builds the
    publishable edition (copyright gate, no internal notes, credits page, notice)."""
    works, profiles, pd = catalog.load(), enrich.load_profiles(), load_place_data()
    out.mkdir(parents=True, exist_ok=True)
    for f in TEMPLATE.iterdir():
        if f.is_file():
            shutil.copy2(f, out / f.name)
    for old in list(out.glob("data*.js")):
        old.unlink()
    (out / "credits.html").unlink(missing_ok=True)
    index, problems, totals, withheld, datas = [], [], {"works": 0, "with_image": 0, "journeys": 0}, {}, []
    for cid in collection_ids(works):
        data = build_data(works, profiles, cid, places=pd["places"], titles=pd.get("titles"),
                          artist_places=pd.get("artists"), depicted=pd.get("depicted"), public=public)
        problems += data.pop("problems", [])
        withheld.update(data.pop("withheld", {}))
        datas.append(data)
        js = "window.MODERNISME = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n"
        (out / f"data-{cid}.js").write_text(js, encoding="utf-8")
        index.append(_index_entry(data))
        totals["works"] += len(data["works"])
        totals["with_image"] += sum(1 for e in data["works"] if "img" in e)
        totals["journeys"] += len(data["journeys"])
    edition = {"public": True, "contact": PUBLIC_CONTACT} if public else {"public": False}
    (out / "collections.js").write_text(
        "window.MX_COLLECTIONS = " + json.dumps(index, ensure_ascii=False, separators=(",", ":")) + ";\n"
        + "window.MX_EDITION = " + json.dumps(edition, ensure_ascii=False) + ";\n",
        encoding="utf-8")
    if public:
        (out / "credits.html").write_text(credits_page(datas), encoding="utf-8")
    return {**totals, "collections": [c["id"] for c in index], "problems": problems, "path": out / "index.html",
            "withheld": withheld}
