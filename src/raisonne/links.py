"""Link-only pointers to a work's pages elsewhere, taken from Wikidata (never fetched).

Museum sites such as the MNAC and the Reina Sofía block automated clients, so the project
does not visit them; it records the page URL Wikidata already holds for a person to open.
"""
from __future__ import annotations

from .http import Http
from .wikidata import SPARQL

# Wikidata property -> (link kind, URL template or None when the value is already a URL)
PROPERTIES = {
    "P973": ("lender_page", None),  # described at URL (mostly MNAC collection pages)
    "P4701": ("google_arts_culture", "https://artsandculture.google.com/asset/wd/{}"),
}

QUERY = """
SELECT ?item ?prop ?val WHERE {
  VALUES ?item { %(items)s }
  VALUES ?prop { %(props)s }
  ?item ?prop ?val .
}
"""

BATCH = 100


def parse_links(sparql_json: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for row in sparql_json["results"]["bindings"]:
        qid = row["item"]["value"].rsplit("/", 1)[-1]
        pid = row["prop"]["value"].rsplit("/", 1)[-1]
        kind, template = PROPERTIES[pid]
        val = row["val"]["value"]
        url = template.format(val) if template else val
        link = {"url": url, "kind": kind, "source": "wikidata", "via": f"wikidata {pid}"}
        if link not in out.setdefault(qid, []):
            out[qid].append(link)
    return out


def links_for(http: Http, qids: list[str]) -> dict[str, list[dict]]:
    props = " ".join(f"wdt:{p}" for p in PROPERTIES)
    out: dict[str, list[dict]] = {}
    qids = sorted(set(qids))
    for i in range(0, len(qids), BATCH):
        items = " ".join(f"wd:{q}" for q in qids[i:i + BATCH])
        resp = http.get_json(SPARQL, {"query": QUERY % {"items": items, "props": props}, "format": "json"})
        for qid, links in parse_links(resp).items():
            out.setdefault(qid, []).extend(links)
    return out


def catalogue_links(works, artists: dict[str, dict]) -> int:
    """A link to each catalogue number's page in an online catalogue raisonné, for catalogues the collection
    file gives a `url` template ("https://.../artworks/{}"); only numbers we already hold, never fetched
    (Degas: Schulman's catalogue, linked rather than copied, SPEC M10 decisions). Returns links added."""
    added = 0
    for w in works:
        for cat in artists.get(w.artist or "", {}).get("catalogues", []):
            if not cat.get("url") or w.excluded:
                continue
            for n in w.catalogue_numbers.get(cat["code"], []):
                source = w.provenance.get("catalogue_numbers", {}).get("source", "wikidata")
                link = {"url": cat["url"].format(n), "kind": "catalogue_page", "source": source,
                        "via": f"catalogue {cat['code']} {n}"}
                added += w.add_link(link)
    return added
