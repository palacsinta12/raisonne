"""Context for the explorer: artist profiles and each work's description, subjects and history.

Official APIs only (Wikidata wbgetentities, Wikipedia REST page summary), through the polite,
caching Http client. Values are stored with source `wikidata` / `web` and never change a record's
identity fields or status.

    python -m raisonne enrich
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

from . import dates
from .http import Http
from .model import Status, Work

API = "https://www.wikidata.org/w/api.php"
PROFILES_PATH = Path(__file__).resolve().parents[2] / "data" / "artist_profiles.json"
LANGS = ("en", "ca", "es", "de", "fr")
BATCH = 50

# Work history: who owned it, which collection held it, where it was shown.
HISTORY_PROPS = {"P127": "owner", "P195": "collection", "P608": "exhibition"}
SUBJECT_PROPS = ("P180",)  # depicts
# Facets: what kind of object, how it was made, in which style, what genre, where it was made.
FACET_PROPS = {"category": "P31", "materials": "P186", "movements": "P135", "genres": "P136", "created_in": "P1071"}
WIKI_LANGS = ("en", "ca", "es")
GENERIC_DESC = re.compile(
    r"^((painting|drawing|artwork|work|print|poster|photograph)( by [^()]+)?( \(.*\))?"
    r"|(obra|pintura|quadre|dibuix|cuadro|dibujo|cartell|cartel)( de| del| d'| d’)\s?.*"
    r"|(peinture|tableau|dessin|Gemälde|Zeichnung) (de|von) .*)$", re.I)


def _get_entities(http: Http, ids: list[str], props: str) -> dict:
    out = {}
    ids = sorted(set(ids))
    for i in range(0, len(ids), BATCH):
        r = http.get_json(API, {"action": "wbgetentities", "ids": "|".join(ids[i:i + BATCH]), "props": props,
                                "languages": "|".join(LANGS), "format": "json"})
        out.update(r.get("entities", {}))
    return out


def _pick(lang_map: dict) -> str | None:
    for lang in LANGS:
        if lang in lang_map:
            return lang_map[lang]["value"]
    return None


def _time(snak_or_qualifiers: dict, prop: str) -> str | None:
    """Year from a qualifier (e.g. P580 start time), as 'YYYY'."""
    for q in snak_or_qualifiers.get(prop, []):
        v = q.get("datavalue", {}).get("value", {})
        m = re.match(r"[+-]?(\d{4})", v.get("time", ""))
        if m:
            return m.group(1)
    return None


def _item_values(claims: dict, prop: str) -> list[tuple[str, dict]]:
    out = []
    for c in claims.get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and v.get("id"):
            out.append((v["id"], c.get("qualifiers", {})))
    return out


CIRCA = "Q5727902"


def _year_of(v: dict) -> int | None:
    m = re.match(r"([+-]?)(\d{1,4})", v.get("time", ""))
    return None if not m else int(m.group(2)) * (-1 if m.group(1) == "-" else 1)


def _span(c: dict) -> tuple[int, int] | None:
    """The years an inception claim covers at its precision (a century claim covers 100 years)."""
    v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
    if not isinstance(v, dict) or _year_of(v) is None:
        return None
    y, prec = _year_of(v), v.get("precision", 9)
    if prec >= 9:
        return y, y
    if prec == 8:
        return y // 10 * 10, y // 10 * 10 + 9
    if prec == 7:
        n = (y - 1) // 100 + 1
        return (n - 1) * 100 + 1, n * 100
    return None


def _pick_inception(cs: list[dict], life: tuple[int | None, int | None] | None) -> dict | None:
    """The preferred-rank claim; else, when there are several, the first that falls within the painter's
    life (Riquer's 'Pintura sense títol' has +1800 and +1900 at century precision; only the 19th century
    is possible). Else the first claim."""
    pref = next((x for x in cs if x.get("rank") == "preferred"), None)
    if pref or not cs:
        return pref
    if life and len(cs) > 1:
        born, died = life
        for c in cs:
            sp = _span(c)
            if sp and (born is None or sp[1] >= born) and (died is None or sp[0] <= died):
                return c
    return cs[0]


def year_text(claims: dict, life: tuple[int | None, int | None] | None = None) -> str | None:
    """Inception (P571) written as precisely as Wikidata states it: '1907', 'c. 1907', '1890s',
    '1890–1899' (earliest/latest date qualifiers), '20th century'. SPARQL's plain value loses this.
    life = (born, died) of the painter, used only to choose between several inception values."""
    cs = [x for x in claims.get("P571", []) if x.get("rank") != "deprecated"]
    c = _pick_inception(cs, life)
    v = (c or {}).get("mainsnak", {}).get("datavalue", {}).get("value")
    if not isinstance(v, dict) or _year_of(v) is None:
        return None
    y, prec, q = _year_of(v), v.get("precision", 9), c.get("qualifiers", {})
    circa = any(x.get("datavalue", {}).get("value", {}).get("id") == CIRCA for x in q.get("P1480", []))
    lo = next((_year_of(x["datavalue"]["value"]) for x in q.get("P1319", []) if "datavalue" in x), None)
    hi = next((_year_of(x["datavalue"]["value"]) for x in q.get("P1326", []) if "datavalue" in x), None)
    if prec >= 9:
        return f"c. {y}" if circa else str(y)
    if lo and hi and lo <= hi:
        return f"{lo}–{hi}" if lo != hi else str(lo)
    if prec == 8:
        return f"{y // 10 * 10}s"
    if prec == 7:
        n = (y - 1) // 100 + 1
        return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')} century"
    return None


def inception_iso(claims: dict, life: tuple[int | None, int | None] | None = None) -> str | None:
    """The inception as an ISO date when Wikidata states the month (precision 10) or the day (11)."""
    c = _pick_inception([x for x in claims.get("P571", []) if x.get("rank") != "deprecated"], life)
    v = (c or {}).get("mainsnak", {}).get("datavalue", {}).get("value")
    if not isinstance(v, dict) or v.get("precision", 9) < 10:
        return None
    m = re.match(r"\+(\d{4})-(\d{2})-(\d{2})", v.get("time", ""))
    if not m or m.group(2) == "00":
        return None
    return f"{m.group(1)}-{m.group(2)}" + (f"-{m.group(3)}" if v["precision"] >= 11 and m.group(3) != "00" else "")


def parse_work(entity: dict, life: tuple[int | None, int | None] | None = None) -> dict:
    """{description, subject_ids, history: [{kind, id, start, end}]} from one work entity."""
    claims = entity.get("claims", {})
    desc = _pick(entity.get("descriptions", {}))
    if desc and GENERIC_DESC.match(desc.strip()):
        desc = None  # "painting by Joaquim Mir" adds nothing
    history = []
    collections = {qid for qid, _ in _item_values(claims, "P195")}
    for prop, kind in HISTORY_PROPS.items():
        for qid, quals in _item_values(claims, prop):
            if kind == "owner" and qid in collections and not quals:
                continue  # the museum as both owner and collection: list it once
            start = _time(quals, "P580") or _time(quals, "P585")
            history.append({"kind": kind, "id": qid, "start": start, "end": _time(quals, "P582")})
    subjects = [qid for prop in SUBJECT_PROPS for qid, _ in _item_values(claims, prop)]
    facets = {name: [qid for qid, _ in _item_values(claims, prop)] for name, prop in FACET_PROPS.items()}
    links = entity.get("sitelinks", {})
    wiki = next(((lang, links[f"{lang}wiki"]["title"]) for lang in WIKI_LANGS if f"{lang}wiki" in links), None)
    return {"description": desc, "subject_ids": subjects, "history": history, "facet_ids": facets, "wiki": wiki,
            "year": year_text(claims, life), "date_iso": inception_iso(claims, life)}


def titles_from_entity(entity: dict, langs: list[str]) -> tuple[str | None, list[str]]:
    """(display title, alternative titles) from an entity's labels and aliases in every language: the title is
    the label in the first of `langs` that has one; the alternatives are every other distinct label and alias,
    `langs` first (so English and the original language lead), so the work can be found in any language."""
    labels = {lang: v["value"] for lang, v in entity.get("labels", {}).items()}
    title = next((labels[l] for l in langs if l in labels), None)
    order = [l for l in langs if l in labels] + sorted(l for l in labels if l not in langs)
    seen, alts = {(title or "").casefold()}, []
    values = [labels[l] for l in order] + [a["value"] for l in langs + sorted(entity.get("aliases", {}))
                                           for a in entity.get("aliases", {}).get(l, [])]
    for v in values:
        if v and v.casefold() not in seen:
            seen.add(v.casefold())
            alts.append(v)
    return title, alts


def _get_all_titles(http: Http, ids: list[str]) -> dict:
    """Labels and aliases in every language (no language filter)."""
    out = {}
    ids = sorted(set(ids))
    for i in range(0, len(ids), BATCH):
        r = http.get_json(API, {"action": "wbgetentities", "ids": "|".join(ids[i:i + BATCH]), "props": "labels|aliases",
                                "format": "json"})
        out.update(r.get("entities", {}))
    return out


def apply_titles(w: Work, entity: dict, langs: list[str]) -> bool:
    """Set the display title (only when it came from Wikidata) and add the alternative titles. Returns changed."""
    title, alts = titles_from_entity(entity, langs)
    before = (w.title_original, list(w.title_alt))
    if title and w.provenance.get("title_original", {}).get("source") in ("wikidata", None) and w.title_original != title:
        if w.title_original and w.title_original.casefold() not in {a.casefold() for a in alts}:
            alts.append(w.title_original)
        w.set("title_original", title, "wikidata")
    elif title and title.casefold() != (w.title_original or "").casefold():
        alts.insert(0, title)   # the title came from another source: Wikidata's own title is an alternative
    merged = list(w.title_alt) + [a for a in alts if a.casefold() not in {x.casefold() for x in w.title_alt}
                                  and a.casefold() != (w.title_original or "").casefold()]
    if merged != w.title_alt:
        w.set("title_alt", merged, "wikidata")
    return before != (w.title_original, list(w.title_alt))


def enrich_titles(http: Http, works: dict[str, Work]) -> int:
    """All-language titles for every Wikidata record (owner, 2026-11-30)."""
    from . import config
    todo = [w for w in works.values() if w.wikidata_id and w.status is not Status.CONFIRMED]
    ents = _get_all_titles(http, [w.wikidata_id for w in todo])
    changed = 0
    for w in todo:
        e = ents.get(w.wikidata_id)
        if e and "missing" not in e:
            changed += apply_titles(w, e, config.title_langs(w.collections[0] if w.collections else None))
    return changed


def enrich_works(http: Http, works: dict[str, Work]) -> int:
    """Fill description / subjects / history from Wikidata. Returns the number of records changed."""
    todo = [w for w in works.values() if w.wikidata_id and w.status is not Status.CONFIRMED]
    # Wikidata items folded into a record as the same work: their history (owners, collections, exhibitions)
    # is the work's history too, so it is added to the record's own (a painting that changed hands is often
    # two items, one per collection's import)
    folded = {w.id: [m[3:] for m in w.merged_from if m.startswith("wd-Q") and m[3:] != w.wikidata_id] for w in todo}
    entities = _get_entities(http, [w.wikidata_id for w in todo] + [q for qs in folded.values() for q in qs],
                             "claims|descriptions|sitelinks")
    profiles = load_profiles()

    def life(artist):
        p = profiles.get(artist or "", {})
        born, died = (int(p[k]) if str(p.get(k) or "").isdigit() else None for k in ("born", "died"))
        return (born, died) if born or died else None
    artist_of = {w.wikidata_id: w.artist for w in todo}
    parsed = {qid: parse_work(e, life(artist_of.get(qid))) for qid, e in entities.items() if "missing" not in e}
    ref_ids = ({r["id"] for p in parsed.values() for r in p["history"]}
               | {s for p in parsed.values() for s in p["subject_ids"]}
               | {q for p in parsed.values() for ids in p["facet_ids"].values() for q in ids})
    labels = {qid: _pick(e.get("labels", {})) for qid, e in _get_entities(http, list(ref_ids), "labels").items()}

    def named(ids):
        return list(dict.fromkeys(labels[q] for q in ids if labels.get(q)))

    changed = 0
    for w in todo:
        p = parsed.get(w.wikidata_id)
        if not p:
            continue
        hist = p["history"] + [h for q in folded[w.id] for h in parsed.get(q, {}).get("history", [])]
        hist = list({(h["kind"], h["id"], h["start"], h["end"]): h for h in hist}.values())
        dated = {(h["kind"], h["id"]) for h in hist if h["start"] or h["end"]}   # an undated repeat of a dated entry adds nothing
        hist = [h for h in hist if h["start"] or h["end"] or (h["kind"], h["id"]) not in dated]
        history = [{"kind": h["kind"], "label": labels.get(h["id"]) or h["id"], "start": h["start"], "end": h["end"],
                    "wikidata_id": h["id"]} for h in hist]
        values = {"description": p["description"], "subjects": named(p["subject_ids"]), "history": history,
                  **{name: named(ids) for name, ids in p["facet_ids"].items()}}
        values["created_in"] = (values["created_in"] or [None])[0]
        if p["wiki"]:
            values["wikipedia"] = wikipedia_summary(http, p["wiki"][1], p["wiki"][0])
        # A Wikidata year is rewritten as precisely as Wikidata states it (decade, century, range, circa);
        # years from other sources are left alone.
        if p["year"] and w.year != p["year"] and w.provenance.get("year", {}).get("source") in ("wikidata", None):
            values["year"] = p["year"]
        before = {k: getattr(w, k) for k in values}
        for name, value in values.items():
            if value not in (None, [], ""):
                w.set(name, value, "wikidata" if name != "wikipedia" else "web")
        changed += before != {k: getattr(w, k) for k in values}
        # a day or month stated by Wikidata is kept in the structured date (dates.py), the year text stays
        if p.get("date_iso") and w.provenance.get("year", {}).get("source") in ("wikidata", None):
            dates.precise(p["date_iso"], "wikidata", w)
    return changed


def parse_artist(entity: dict, labels: dict[str, str]) -> dict:
    claims = entity.get("claims", {})

    def first_item(prop):
        v = _item_values(claims, prop)
        return labels.get(v[0][0]) if v else None

    def year(prop):
        for c in claims.get(prop, []):
            m = re.match(r"[+-]?(\d{4})", c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("time", ""))
            if m:
                return m.group(1)
        return None

    image = None
    for c in claims.get("P18", []):
        image = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        break
    return {
        "wikidata_id": entity["id"],
        "label": _pick(entity.get("labels", {})),
        "description": _pick(entity.get("descriptions", {})),
        "born": year("P569"), "born_in": first_item("P19"),
        "died": year("P570"), "died_in": first_item("P20"),
        "movements": [labels[q] for q, _ in _item_values(claims, "P135") if labels.get(q)],
        "image_file": image,
        "enwiki": entity.get("sitelinks", {}).get("enwiki", {}).get("title"),
    }


def wikipedia_summary(http: Http, title: str, lang: str = "en") -> dict | None:
    """Lead-section summary from the Wikipedia REST API (text CC BY-SA 4.0, attributed)."""
    url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}"
    try:
        r = http.get_json(url)
    except Exception:  # noqa: BLE001 - a missing summary is not an error for the catalog
        return None
    if not r.get("extract"):
        return None
    return {"text": r["extract"], "url": r.get("content_urls", {}).get("desktop", {}).get("page"),
            "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
            "attribution": f"Wikipedia ({lang}), '{title}'"}


def artist_profiles(http: Http, artists: dict[str, str]) -> dict[str, dict]:
    """name -> profile, for {name: QID}."""
    entities = _get_entities(http, list(artists.values()), "labels|descriptions|claims|sitelinks")
    refs = set()
    for e in entities.values():
        for prop in ("P19", "P20", "P135"):
            refs |= {q for q, _ in _item_values(e.get("claims", {}), prop)}
    labels = {qid: _pick(e.get("labels", {})) for qid, e in _get_entities(http, list(refs), "labels").items()}
    out = {}
    for name, qid in artists.items():
        if qid not in entities:
            continue
        prof = parse_artist(entities[qid], labels)
        prof["name"] = name
        if prof["enwiki"]:
            prof["bio"] = wikipedia_summary(http, prof["enwiki"])
        out[name] = prof
    return out


def save_profiles(profiles: dict, path: Path = PROFILES_PATH) -> None:
    payload = {"_note": "Generated by `python -m raisonne enrich` from Wikidata and the Wikipedia REST API. "
                        "Bios are Wikipedia text under CC BY-SA 4.0 and must be shown with their attribution.",
               "artists": profiles}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_profiles(path: Path = PROFILES_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["artists"] if path.exists() else {}
