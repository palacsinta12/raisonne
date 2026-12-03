"""Wikidata access: list an artist's works with labels, dates, dimensions, collection, images."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote

from .http import Http

SPARQL = "https://query.wikidata.org/sparql"
LABEL_LANGS = ("ca", "es", "de", "en", "fr")

# Wikidata unit QIDs -> factor to centimetres
UNIT_TO_CM = {
    "http://www.wikidata.org/entity/Q174728": 1.0,    # centimetre
    "http://www.wikidata.org/entity/Q174789": 0.1,    # millimetre
    "http://www.wikidata.org/entity/Q11573": 100.0,   # metre
}

WORKS_QUERY = """
SELECT ?item ?label ?inception ?hAmt ?hUnit ?wAmt ?wUnit ?collLabel ?inv ?image ?commonscat WHERE {
  ?item wdt:P170 wd:%(qid)s .
  OPTIONAL { ?item rdfs:label ?label FILTER(LANG(?label) IN (%(langs)s)) }
  OPTIONAL { ?item wdt:P571 ?inception }
  OPTIONAL { ?item p:P2048/psv:P2048 [ wikibase:quantityAmount ?hAmt; wikibase:quantityUnit ?hUnit ] }
  OPTIONAL { ?item p:P2049/psv:P2049 [ wikibase:quantityAmount ?wAmt; wikibase:quantityUnit ?wUnit ] }
  OPTIONAL { ?item wdt:P195 ?coll . ?coll rdfs:label ?collLabel FILTER(LANG(?collLabel) IN ("en","ca","es")) }
  OPTIONAL { ?item wdt:P217 ?inv }
  OPTIONAL { ?item wdt:P18 ?image }
  OPTIONAL { ?item wdt:P373 ?commonscat }
}
"""


def load_artist_info() -> dict[str, dict]:
    """name -> {wikidata_id, commons_category, collections, discover, home}, from collections/*.toml."""
    from . import config
    return config.artists()


def load_artists() -> dict[str, str]:
    return {name: a["wikidata_id"] for name, a in load_artist_info().items()}


def artist_names(http: Http, qid: str) -> list[str]:
    """The artist's Wikidata labels and aliases in any language (for matching creator names)."""
    r = http.get_json("https://www.wikidata.org/w/api.php", {"action": "wbgetentities", "ids": qid,
                                                             "props": "labels|aliases", "format": "json"})
    e = r.get("entities", {}).get(qid, {})
    names = [v["value"] for v in e.get("labels", {}).values()]
    names += [v["value"] for vs in e.get("aliases", {}).values() for v in vs]
    return list(dict.fromkeys(names))


def _cm(amount: str, unit: str) -> float | None:
    factor = UNIT_TO_CM.get(unit)
    return None if factor is None else round(float(amount) * factor, 2)


def parse_works(sparql_json: dict) -> list[dict]:
    """Collapse SPARQL rows (one per value combination) into one dict per item."""
    out: dict[str, dict] = {}
    for row in sparql_json["results"]["bindings"]:
        v = {k: x["value"] for k, x in row.items()}
        lang = {k: x.get("xml:lang") for k, x in row.items()}
        qid = v["item"].rsplit("/", 1)[-1]
        w = out.setdefault(qid, {
            "wikidata_id": qid, "labels": {}, "years": [], "dims_cm": [], "collections": [],
            "inventory": [], "images": [], "commons_category": None,
        })
        if "label" in v:
            w["labels"][lang["label"]] = v["label"]
        m = re.match(r"(-?\d{1,4})-", v.get("inception", ""))
        if m:
            y = int(m.group(1))
            if y not in w["years"]:
                w["years"].append(y)
        if "hAmt" in v and "wAmt" in v:
            d = (_cm(v["hAmt"], v["hUnit"]), _cm(v["wAmt"], v["wUnit"]))
            if None not in d and list(d) not in w["dims_cm"]:
                w["dims_cm"].append(list(d))
        if "collLabel" in v and v["collLabel"] not in w["collections"]:
            w["collections"].append(v["collLabel"])
        if "inv" in v and v["inv"] not in w["inventory"]:
            w["inventory"].append(v["inv"])
        if "image" in v:
            fname = unquote(v["image"].rsplit("/", 1)[-1])
            if fname not in w["images"]:
                w["images"].append(fname)
        if "commonscat" in v:
            w["commons_category"] = v["commonscat"]
    for w in out.values():
        w["years"].sort()
    return list(out.values())


def catalogue_numbers(http: Http, artist_qid: str, catalogues: list[dict]) -> dict[str, dict[str, list[str]]]:
    """Item -> {code: [numbers]} from P528 (catalogue code) qualified by P972 (catalogue), for the
    catalogues the collection file names ({code, wikidata_id}); the code prefix is stripped."""
    # `also_wikidata_ids`: other Wikidata items for the same numbering (Monet: the 1974-91 volumes and the 1996 edition)
    codes = {q: c["code"] for c in catalogues for q in [c.get("wikidata_id"), *c.get("also_wikidata_ids", [])] if q}
    if not codes:   # a catalogue with no Wikidata item (Courthion 1980) is read from other sources only
        return {}
    query = ("SELECT ?item ?num ?cat WHERE { ?item wdt:P170 wd:%s; p:P528 ?s. ?s ps:P528 ?num; pq:P972 ?cat. "
             "VALUES ?cat { %s } }") % (artist_qid, " ".join(f"wd:{q}" for q in codes))
    out: dict[str, dict[str, list[str]]] = {}
    for row in http.get_json(SPARQL, {"query": query, "format": "json"})["results"]["bindings"]:
        qid = row["item"]["value"].rsplit("/", 1)[-1]
        code = codes[row["cat"]["value"].rsplit("/", 1)[-1]]
        num = strip_code(code, row["num"]["value"])
        if re.match(r"non\b|non-", num, re.I):   # "Non-D": "not in Daulte" is a statement, not a number
            continue
        nums = out.setdefault(qid, {}).setdefault(code, [])
        if num not in nums:
            nums.append(num)
    return out


def strip_code(code: str, value: str) -> str:
    """'F474a' -> '474a', 'JH Add. 21' -> 'Add. 21', '474' -> '474'."""
    v = value.strip()
    if v.upper().startswith(code.upper()):
        v = v[len(code):].lstrip(" -")   # Degas "MS-821"
    # Lemoisne numbers run on across his volumes: "I-142" is volume I, number 142; "877." is 877
    v = re.sub(r"^[IVX]+-(?=\d)", "", v.strip()).rstrip(".")
    # "827 a" -> "827a": a letter suffix is written with or without a space (Monet W 827a on Wikidata)
    return re.sub(r"^(\d+)\s+([a-z])$", r"\1\2", v.strip())


def works_by_artist(http: Http, artist_qid: str) -> list[dict]:
    langs = ",".join(f'"{l}"' for l in LABEL_LANGS)
    query = WORKS_QUERY % {"qid": artist_qid, "langs": langs}
    return parse_works(http.get_json(SPARQL, {"query": query, "format": "json"}))
