"""Map places: where works were made, where they are kept, where each artist lived (SPEC: Places view).

    python -m raisonne places   -> data/places.json (places, artists' places, places read from titles)

Wikidata only (wbgetentities, wbsearchentities, SPARQL), through the polite caching Http client:
- holders: the Wikidata ids already in each work's history (P195 collection / P127 owner);
- places made: each work's P1071 (location of creation);
- Biblioteca de Catalunya inventory sections and other names: wbsearchentities, limited to Spain, France
  and Andorra, and only results that have coordinates;
- artists: P19 birth, P20 death, P551 residence and P937 work location, with their dates;
- titles: place names in a work's title ("Carrer d'Alforja", "Paisatge de Miravet"), matched against a
  gazetteer of the municipalities of Catalonia, the Balearic Islands and Andorra plus a short list of
  places these painters worked in. These are derived when the explorer is built, shown as "read from the
  title", and never written into the catalog record.

Coordinates come from the place's own P625, else from the item it belongs to (part of, parent
organisation, headquarters, location, administrative unit). A name Wikidata cannot resolve keeps its
earlier value: the starter table was written by Claude (source llm) and stays flagged in the explorer.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import enrich
from .http import Http
from .model import Status, Work, now_iso

PATH = Path(__file__).resolve().parents[2] / "data" / "places.json"
SPARQL = "https://query.wikidata.org/sparql"
COUNTRIES = {"Q29", "Q142", "Q228"}            # Spain, France, Andorra: where search results may lie
PARENT_PROPS = ("P361", "P749", "P159", "P276", "P131")  # part of, parent org, HQ, location, admin unit
ARTIST_PROPS = {"P19": "born", "P20": "died", "P551": "lived", "P937": "worked"}
GAZETTEER_QUERY = """
SELECT DISTINCT ?m ?label ?c WHERE {
  VALUES ?region { wd:Q5705 wd:Q5765 wd:Q228 }
  ?m wdt:P131+ ?region; wdt:P625 ?c.
  { ?m wdt:P31/wdt:P279* wd:Q2074737 } UNION { ?m wdt:P31 wd:Q24279 } UNION { ?m wdt:P31 wd:Q33146 }
  ?m rdfs:label ?label. FILTER(LANG(?label) IN ("ca", "es"))
}"""
# Places outside the gazetteer's regions that titles of these painters name (searched on Wikidata).
EXTRA_TITLE_PLACES = ("Paris", "Montmartre", "Madrid", "Granada", "Toledo", "Ávila", "Segòvia", "Sevilla",
                      "Mallorca", "Menorca", "Eivissa", "Montserrat", "Venècia", "Roma", "Londres", "Brussel·les")
# Municipality names that are also ordinary words or too generic to read from a title.
TITLE_STOP = {"torrent", "carme", "sort", "mura", "vila", "riba", "port", "sales", "bell", "pont", "rosa", "gallina", "el pont", "la riba",
              "les planes", "la torre", "la pobla", "el port", "la vall", "el far", "les cases", "els prats", "la bisbal",
              "font", "sant jordi", "sant joan", "sant pere", "sant martí", "santa maria", "la selva", "el bruc"}
# Portrait titles name sitters ("Retrat de Carme de Castellví"), not places.
PORTRAIT = re.compile(r"^\W*(retrat|retrato|portrait|portret|bildnis|autoretrat|autorretrato|self-portrait)\b", re.I)
# Depicted items that are not points: rivers, canals, seas, regions, mountain ranges, islands groups.
NOT_POINTS = {"Q4022", "Q12284", "Q165", "Q82794", "Q1620908", "Q36784", "Q46831", "Q33837", "Q202199", "Q15284"}
COUNTRYLIKE = {"Q6256", "Q3624078", "Q10742", "Q7275", "Q3336843", "Q35657", "Q107390", "Q1250464"}
TITLE_LEAD = r"(?:^|\b(?:de|del|d'|d’|a|à|al|en|at|in|of|near|prop de|vora|sobre)\s*|[,.(:;]\s*|\s-\s)"


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").replace("’", "'")).strip().casefold()


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    import math
    r = math.pi / 180
    x = (b[1] - a[1]) * r * math.cos((a[0] + b[0]) * r / 2)
    return math.hypot(x, (b[0] - a[0]) * r) * 6371


def load(path: Path = PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"places": []}


def save(data: dict, path: Path = PATH) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------- Wikidata helpers ----------
def _coord(entity: dict) -> tuple[float, float] | None:
    for c in entity.get("claims", {}).get("P625", []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and "latitude" in v and (v.get("globe") or "").endswith("Q2"):
            return round(v["latitude"], 5), round(v["longitude"], 5)
    return None


def _items(entity: dict, prop: str) -> list[str]:
    return [q for q, _ in enrich._item_values(entity.get("claims", {}), prop)]


def resolve_coords(http: Http, qids: set[str]) -> dict[str, dict]:
    """qid -> {lat, lon, via, label, city, countries}; via is None when the item has its own P625."""
    ents = enrich._get_entities(http, list(qids), "labels|claims")
    out, need = {}, {}
    for q in qids:
        e = ents.get(q, {})
        if "missing" in e or not e:
            continue
        c = _coord(e)
        if c:
            out[q] = {"lat": c[0], "lon": c[1], "via": None}
        else:
            for prop in PARENT_PROPS:
                if _items(e, prop):
                    need[q] = (prop, _items(e, prop)[0]); break
    parents = enrich._get_entities(http, [p for _, p in need.values()], "labels|claims") if need else {}
    grand = {}
    for q, (prop, p) in need.items():
        c = _coord(parents.get(p, {}))
        if c:
            out[q] = {"lat": c[0], "lon": c[1], "via": f"{prop}:{p}"}
        elif _items(parents.get(p, {}), "P131"):
            grand[q] = (prop, p, _items(parents[p], "P131")[0])
    if grand:
        gents = enrich._get_entities(http, [g for *_, g in grand.values()], "labels|claims")
        for q, (prop, p, g) in grand.items():
            c = _coord(gents.get(g, {}))
            if c:
                out[q] = {"lat": c[0], "lon": c[1], "via": f"{prop}:{p}/P131:{g}"}
    for q in [q for q in out if set(_items(ents.get(q, {}), "P31")) & COUNTRYLIKE or _items(ents.get(q, {}), "P297")]:
        del out[q]   # countries and regions are not points on a map
    cities = {q: _items(ents[q], "P131")[:1] for q in out if q in ents}
    city_ents = enrich._get_entities(http, [c[0] for c in cities.values() if c], "labels") if cities else {}
    for q, info in out.items():
        e = ents.get(q, {})
        info["label"] = enrich._pick(e.get("labels", {}))
        city = cities.get(q)
        info["city"] = enrich._pick(city_ents.get(city[0], {}).get("labels", {})) if city else None
        info["countries"] = set(_items(e, "P17"))
    return out


def search_holder(http: Http, name: str) -> str | None:
    """A museum or collection whose Wikidata label is exactly `name` (any country) and has coordinates."""
    for lang in ("ca", "es", "en", "fr"):
        r = http.get_json(enrich.API, {"action": "wbsearchentities", "search": name, "language": lang,
                                       "uselang": lang, "type": "item", "limit": "5", "format": "json"})
        exact = [h["id"] for h in r.get("search", []) if _norm(h.get("label", "")) == _norm(name)]
        if exact:
            ents = enrich._get_entities(http, exact, "labels|claims")
            for q in exact:
                if _coord(ents.get(q, {})) or _items(ents.get(q, {}), "P131"):
                    return q
    return None


def search_place(http: Http, name: str) -> str | None:
    """The first Wikidata item named `name` that lies in Spain, France or Andorra and has coordinates."""
    hits = []
    for lang in ("ca", "es", "en"):
        r = http.get_json(enrich.API, {"action": "wbsearchentities", "search": name, "language": lang,
                                       "uselang": lang, "type": "item", "limit": "7", "format": "json"})
        hits += [h["id"] for h in r.get("search", []) if h["id"] not in hits]
        if hits:
            break
    if not hits:
        return None
    ents = enrich._get_entities(http, hits, "labels|claims")
    for q in hits:
        e = ents.get(q, {})
        if _coord(e) and set(_items(e, "P17")) & COUNTRIES:
            return q
    return None


# ---------- what the catalog names ----------
def holder_ids(works: dict[str, Work]) -> dict[str, str]:
    """Holder name (first part of `lender`) -> Wikidata id, from the ids in the works' history."""
    votes: dict[str, Counter] = defaultdict(Counter)
    for w in works.values():
        if w.excluded or not w.lender:
            continue
        names = [s.strip() for s in w.lender.split(";") if s.strip()]
        # the history entry whose label is the earliest of the lender's names decides (a lender line can
        # list two institutions: "Museu Goya; Goya Museum; Musée d'Orsay")
        hits = sorted((names.index(h["label"]), h["kind"] != "collection", h["wikidata_id"]) for h in w.history
                      if h.get("wikidata_id") and h["kind"] in ("collection", "owner") and h["label"] in names)
        if hits:
            votes[names[0]][hits[0][2]] += 1
        cols = {h["wikidata_id"] for h in w.history if h.get("wikidata_id") and h["kind"] == "collection"}
        if names[0] not in votes and len(cols) == 1:   # the lender is written differently from the history label,
            votes[names[0]][cols.pop()] += 1             # but the work is in exactly one collection
    return {name: c.most_common(1)[0][0] for name, c in votes.items()}


def made_ids(http: Http, works: dict[str, Work]) -> dict[str, str]:
    """created_in label -> Wikidata id, re-reading the (cached) entities `enrich` reads."""
    todo = [w for w in works.values() if w.wikidata_id and w.status is not Status.CONFIRMED]
    ents = enrich._get_entities(http, [w.wikidata_id for w in todo], "claims|descriptions|sitelinks")
    ids = {}
    for w in todo:
        if w.created_in and w.wikidata_id in ents:
            got = _items(ents[w.wikidata_id], "P1071")
            if got:
                ids[w.created_in] = got[0]
    return ids


def artist_place_claims(http: Http, artists: dict[str, str]) -> dict[str, list[dict]]:
    """name -> [{kind, qid, start, end}] from P19/P20/P551/P937 (dates from P569/P570 or qualifiers)."""
    ents = enrich._get_entities(http, list(artists.values()), "claims")
    out = {}
    for name, qid in artists.items():
        e = ents.get(qid, {})
        claims = e.get("claims", {})
        born, died = (enrich._time({"x": [c["mainsnak"] for c in claims.get(p, [])]}, "x") for p in ("P569", "P570"))
        rows = []
        for prop, kind in ARTIST_PROPS.items():
            for q, quals in enrich._item_values(claims, prop):
                start = enrich._time(quals, "P580") or enrich._time(quals, "P585")
                end = enrich._time(quals, "P582")
                if kind == "born":
                    start = end = born
                elif kind == "died":
                    start = end = died
                rows.append({"kind": kind, "qid": q, "start": start, "end": end})
        out[name] = rows
    return out


def gazetteer(http: Http) -> dict[str, list[str]]:
    """normalized name -> [qid], municipalities of Catalonia, the Balearic Islands and Andorra."""
    r = http.get_json(SPARQL, {"query": GAZETTEER_QUERY, "format": "json"})
    out: dict[str, list[str]] = defaultdict(list)
    for b in r["results"]["bindings"]:
        q = b["m"]["value"].rsplit("/", 1)[-1]
        name = b["label"]["value"]
        if q not in out[name]:
            out[name].append(q)
    return dict(out)


def title_matcher(names: list[str]):
    """One compiled pattern for all names, longest first (so "Sant Feliu de Guíxols" beats "Guíxols")."""
    keep = sorted((n for n in names if _norm(n) not in TITLE_STOP and len(n) >= 4), key=len, reverse=True)
    if not keep:
        return None
    # not followed by another word or a surname ("Montserrat Casas" is a person)
    return re.compile(TITLE_LEAD + "(" + "|".join(map(re.escape, keep)) + r")(?![\w·'’-])(?!\s+[A-ZÀ-Ý][a-zà-ÿ])")


def title_place(title: str, names_or_matcher) -> str | None:
    """The first place name in a title, introduced like a place ("de Miravet", "Alforja, Tarragona")."""
    if PORTRAIT.search(title):
        return None
    m = names_or_matcher if hasattr(names_or_matcher, "search") else title_matcher(names_or_matcher)
    hit = m.search(title) if m else None
    return hit.group(1) if hit else None


# ---------- build ----------
def build(http: Http, works: dict[str, Work], artists: dict[str, str], old: dict | None = None) -> dict:
    old = old or load()
    places = [dict(p) for p in old.get("places", [])]
    by_qid = {p["wikidata_id"]: p for p in places if p.get("wikidata_id")}
    by_name = {(p["kind"], _norm(n)): p for p in places for n in [p["name"], *p.get("aliases", [])]}
    stamp = now_iso()
    log = Counter()

    def place_for(kind: str, name: str | None, qid: str | None, label_hint: str | None = None) -> dict | None:
        p = by_qid.get(qid) if qid else None
        if p and p["kind"] != kind:
            p = None
        p = p or (by_name.get((kind, _norm(name))) if name else None)
        if p is None:
            if not qid:
                return None
            pid = ("h-" if kind == "holder" else "q-") + qid
            p = {"id": pid, "name": name or label_hint or qid, "kind": kind, "city": None, "lat": None, "lon": None,
                 "aliases": [], "status": Status.AUTO_ACCEPTED.value, "provenance": {}}
            places.append(p); log["new " + kind] += 1
            if name:
                by_name[(kind, _norm(name))] = p
        elif name and (kind, _norm(name)) not in by_name:
            p.setdefault("aliases", []).append(name); by_name[(kind, _norm(name))] = p
        if qid and (not p.get("wikidata_id") or (name and _norm(name) == _norm(p["name"]) and qid not in by_qid)):
            p["wikidata_id"] = qid; by_qid[qid] = p   # the entry's own name decides its item
        return p

    # holders and places made, named by the catalog
    hold = holder_ids(works)
    made = made_ids(http, works)
    for w in works.values():
        if w.excluded:
            continue
        from .site import holder_info
        name, qid, _ = holder_info(w)   # the current holder (a former one is not on the map)
        if name:
            place_for("holder", name, qid or hold.get(name))
        if w.created_in:
            place_for("place", w.created_in, made.get(w.created_in))
    # names without an id (inventory sections, starter entries): search Wikidata
    for p in places:
        if p["kind"] == "place" and not p.get("wikidata_id"):
            q = next((q for n in [p["name"], *p.get("aliases", [])] if (q := search_place(http, n))), None)
            if q and q in by_qid and by_qid[q] is not p:
                continue   # another entry already stands for this item
            if q:
                p["wikidata_id"] = q; by_qid[q] = p; p["_searched"] = 40; log["searched"] += 1
    for p in places:
        if p["kind"] == "holder" and not p.get("wikidata_id"):
            q = next((q for n in [p["name"], *p.get("aliases", [])] if (q := search_holder(http, n))), None)
            if q and q not in by_qid:
                p["wikidata_id"] = q; by_qid[q] = p; p["_searched"] = 10; log["searched holder"] += 1
    # places that guided journeys name (collections/*/journeys/*.json) but no work uses yet
    from .journeys import ROOT as JROOT
    journey_files = sorted(JROOT.glob("collections/*/journeys/*.json"))
    journey_names = {s.get("place", "") for f in journey_files
                     for s in json.loads(f.read_text(encoding="utf-8")).get("stops", [])}
    for name in sorted(journey_names):
        if name and not name.startswith("h-") and ("place", _norm(name)) not in by_name \
                and not any(p["id"] == name for p in places):
            q = search_place(http, name)
            if q:
                place_for("place", name, q)
                log["journey places"] += 1
    # artists' places
    claims = artist_place_claims(http, artists)
    artist_rows: dict[str, list[dict]] = {}
    labels = enrich._get_entities(http, [r["qid"] for rows in claims.values() for r in rows], "labels")
    for name, rows in claims.items():
        out = []
        for r in rows:
            label = enrich._pick(labels.get(r["qid"], {}).get("labels", {}))
            p = place_for("place", label, r["qid"])
            if p:
                out.append({"place": p["id"], "kind": r["kind"], "start": r["start"], "end": r["end"]})
        artist_rows[name] = out
    # titles: gazetteer of municipalities plus a short list of other places
    gaz = gazetteer(http)
    extra = {n: q for n in EXTRA_TITLE_PLACES if (q := search_place(http, n))}
    title_names = {n: qs[0] for n, qs in gaz.items() if len(set(qs)) == 1}
    title_names.update(extra)
    for p in places:   # every place already on the map may be named in a title too
        if p["kind"] == "place":
            for n in [p["name"], *p.get("aliases", [])]:
                if p.get("wikidata_id") and n not in title_names:
                    title_names[n] = p["wikidata_id"]
    matcher = title_matcher(list(title_names))
    titles = {}
    for w in works.values():
        if w.excluded or w.created_in or (w.id.startswith("bc-") and w.notes and "section " in w.notes[0]):
            continue
        for t in dict.fromkeys(x for x in (w.title_original, w.title_de) if x):
            n = title_place(t, matcher)
            if n:
                p = place_for("place", n, title_names[n])
                titles[w.id] = {"place": p["id"], "name": n}
                break
    log["titles"] = len(titles)
    # depicted places: a work with no other place that depicts (P180) a point on the map (a town, a bridge,
    # a windmill; not a river or a region) is placed there, shown as "depicted", never stored in the record
    todo = [w for w in works.values() if w.wikidata_id and w.status is not Status.CONFIRMED]
    wents = enrich._get_entities(http, [w.wikidata_id for w in todo], "claims|descriptions|sitelinks")
    depicts = {}
    for w in todo:
        if w.excluded or w.created_in or w.id in titles or (w.id.startswith("bc-") and w.notes and "section " in w.notes[0]):
            continue
        qs = _items(wents.get(w.wikidata_id, {}), "P180")
        if qs:
            depicts[w.id] = qs
    dents = enrich._get_entities(http, sorted({q for qs in depicts.values() for q in qs}), "labels|claims")
    pointlike = {q for q, e in dents.items() if _coord(e) and not set(_items(e, "P31")) & (COUNTRYLIKE | NOT_POINTS)}
    depicted = {}
    for wid, qs in depicts.items():
        q = next((q for q in qs if q in pointlike), None)
        if q:
            label = enrich._pick(dents[q].get("labels", {})) or q
            p = place_for("place", label, q)
            depicted[wid] = {"place": p["id"], "name": p["name"]}
    log["depicted"] = len(depicted)
    # coordinates from Wikidata for every place with an id
    coords = resolve_coords(http, {p["wikidata_id"] for p in places if p.get("wikidata_id")})
    for p in places:
        c = coords.get(p.get("wikidata_id"))
        limit = p.pop("_searched", None)
        if c and limit and p.get("lat") is not None and _km((p["lat"], p["lon"]), (c["lat"], c["lon"])) > limit:
            log["search rejected (too far from the known position)"] += 1   # a namesake elsewhere
            by_qid.pop(p.pop("wikidata_id"), None)
            continue
        if c:
            p["lat"], p["lon"] = c["lat"], c["lon"]
            if p["name"] == p.get("wikidata_id") and c.get("label"):
                p["name"] = c["label"]
            if not p.get("city"):
                p["city"] = c.get("city") if p["kind"] == "holder" else p["name"]
            for f in ("lat", "lon"):
                p["provenance"][f] = {"source": "wikidata", "checked_at": stamp}
            p["coord_via"] = c["via"]
            log["wikidata coords"] += 1
        elif p["provenance"].get("lat", {}).get("source") == "llm":
            log["still llm"] += 1
    country_ids = {p.get("wikidata_id") for p in places if p.get("wikidata_id") and p["wikidata_id"] not in coords
                   and p["id"].startswith(("q-", "h-Q"))}
    places = [p for p in places if p.get("lat") is not None and p.get("wikidata_id") not in country_ids]
    used = ({r["place"] for rows in artist_rows.values() for r in rows} | {t["place"] for t in titles.values()}
            | {t["place"] for t in depicted.values()}
            | {p["id"] for p in places if p["name"] in journey_names}
            | {p["id"] for p in places if p["kind"] == "holder" or not p["id"].startswith("q-")})
    places = [p for p in places if p["id"] in used or not p["id"].startswith(("q-", "h-Q"))]
    keep = {p["id"] for p in places}
    artist_rows = {a: [r for r in rows if r["place"] in keep] for a, rows in artist_rows.items()}
    titles = {w: t for w, t in titles.items() if t["place"] in keep}
    depicted = {w: t for w, t in depicted.items() if t["place"] in keep}
    for p in places:
        p.setdefault("city", p["name"] if p["kind"] == "place" else None)
    return {"_note": ("Generated by `python -m raisonne places` from Wikidata. Entries Wikidata could not resolve "
                      "keep the starter coordinates written by Claude (source llm, flagged in the explorer). "
                      "Aliases are the names the catalog uses for the same place or holder. `titles`: places read "
                      "from work titles, shown as such, never written into the catalog."),
            "places": places, "artists": artist_rows, "titles": titles, "depicted": depicted,
            "stats": dict(log)}
