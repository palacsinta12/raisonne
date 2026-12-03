"""Europeana: works and image candidates for an artist, via the official Search and Record APIs.

The API key is read from EUROPEANA_API_KEY (environment or .env) and sent as the X-Api-Key
header, so it never appears in URLs, cache files or error messages.

Each item becomes a record `eu-<id>` (needs_review) carrying the image, its pixel size, the
rights statement exactly as Europeana gives it, the IIIF manifest, and the provider's page as a
link. Matching to Wikidata uses the normal SPEC rule (match.match_work); a near-certain match
is then folded into the Wikidata record by catalog.consolidate().
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from ..http import Http
from ..match import norm
from ..model import Image, Status, Work

SEARCH = "https://api.europeana.eu/record/v2/search.json"
RECORD = "https://api.europeana.eu/record/v2{}.json"
ENV_PATH = Path(__file__).resolve().parents[3] / ".env"
ROWS = 100


def api_key() -> str | None:
    if os.environ.get("EUROPEANA_API_KEY"):
        return os.environ["EUROPEANA_API_KEY"]
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "EUROPEANA_API_KEY":
                return v.strip().strip('"') or None
    return None


def search(http: Http, artist: str, names: list[str] | None = None) -> list[dict]:
    """All IMAGE items whose creator is the artist (who: query, paged). A creator counts when it is
    exactly the artist's name or one of `names` (Wikidata labels and aliases of two words or more,
    e.g. "Francesc Xavier Gosé"); never a looser match."""
    items, start = [], 1
    while True:
        r = http.get_json(SEARCH, {"query": f'who:"{artist}"', "media": "true", "rows": str(ROWS),
                                   "start": str(start), "profile": "rich"})
        page = r.get("items", [])
        items += page
        start += len(page)
        if not page or start > r.get("totalResults", 0):
            break
    want = {norm(artist)} | {norm(n) for n in names or [] if len(n.split()) >= 2}
    return [i for i in items
            if i.get("type") == "IMAGE" and any(norm(c) in want for c in i.get("dcCreator", []))]


def _first(v):
    if isinstance(v, dict):
        v = v.get("def") or next(iter(v.values()), None)
    if isinstance(v, list):
        return v[0] if v else None
    return v


def image_from_record(record: dict) -> tuple[Image | None, str | None]:
    """(image candidate, provider page URL) from a Record API response."""
    obj = record["object"]
    for agg in obj.get("aggregations", []):
        shown_by = agg.get("edmIsShownBy")
        rights = _first(agg.get("edmRights"))
        resources = agg.get("webResources", [])
        manifest = next((w["about"] for w in resources if "iiif.europeana.eu" in w.get("about", "")), None)
        page = agg.get("edmIsShownAt")
        for wr in resources:
            if wr.get("about") == shown_by and str(wr.get("ebucoreHasMimeType", "")).startswith("image/"):
                lic = _first(wr.get("webResourceEdmRights")) or rights
                return Image(
                    url=shown_by, kind="europeana",
                    width_px=wr.get("ebucoreWidth"), height_px=wr.get("ebucoreHeight"),
                    license_text=lic, license_url=lic if lic and lic.startswith("http") else None,
                    iiif_manifest=manifest, source_page=page, source="europeana",
                    via=f"europeana ({_first(agg.get('edmDataProvider')) or 'unknown provider'})",
                    credit=_first(agg.get("edmDataProvider")),
                ), page
        if shown_by:
            return Image(url=shown_by, kind="europeana", license_text=rights, iiif_manifest=manifest,
                         source_page=page, source="europeana", via="europeana (size unknown)",
                         credit=_first(agg.get("edmDataProvider"))), page
    return None, None


def _slug(eid: str) -> str:
    return re.sub(r"[^\w]+", "-", eid).strip("-")[:100]


LANG_PREF = ("en", "ca", "es", "def")


def proxy_value(record: dict, field: str) -> str | None:
    """A human-readable value of a proxy field (language-tagged values preferred over '#...' refs)."""
    for proxy in record["object"].get("proxies", []):
        vals = proxy.get(field) or {}
        for lang in LANG_PREF:
            for v in vals.get(lang, []):
                if v and not v.startswith("#") and not v.startswith("http"):
                    return v
    return None


def record_from_item(http: Http, artist: str, item: dict, collection: str | None = None) -> Work:
    from .. import config
    record = http.get_json(RECORD.format(item["id"]))
    titles = [t for t in item.get("title", []) if t]
    w = Work(id=f"eu-{_slug(item['id'])}", collections=[collection or config.home(artist)])
    w.set("artist", artist, "europeana")
    if titles:
        w.set("title_original", titles[0], "europeana")
        w.set("title_alt", titles[1:], "europeana")
    if year := proxy_value(record, "dctermsCreated") or _first(item.get("year")):
        w.set("year", year, "europeana")
    if dims := proxy_value(record, "dctermsExtent"):
        w.set("dimensions_cm", dims.removesuffix(" cm"), "europeana")
    if medium := proxy_value(record, "dctermsMedium"):
        w.set("medium", medium, "europeana")
    if provider := _first(item.get("dataProvider")):
        w.set("lender", provider, "europeana")
    img, page = image_from_record(record)
    if img:
        w.add_image(img)
    if page:
        w.add_link({"url": page, "kind": "lender_page", "source": "europeana", "via": "europeana edmIsShownAt"})
    w.set_status(Status.NEEDS_REVIEW)
    return w


def discover(http: Http, artist: str, collection: str | None = None, names: list[str] | None = None) -> list[Work]:
    key = api_key()
    if not key:
        print("europeana: no EUROPEANA_API_KEY, skipped")
        return []
    http.session.headers["X-Api-Key"] = key
    http.add_secret(key)
    return [record_from_item(http, artist, i, collection) for i in search(http, artist, names)]
