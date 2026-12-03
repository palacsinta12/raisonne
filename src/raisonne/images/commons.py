"""Wikimedia Commons image candidates: size and license copied verbatim from extmetadata."""
from __future__ import annotations

import html
import re
from urllib.parse import unquote

from ..http import Http
from ..model import Image

API = "https://commons.wikimedia.org/w/api.php"
IIPROP = "url|size|extmetadata|mime"
MAX_CATEGORY_FILES = 50
IMAGE_MIMES = {"image/jpeg", "image/png", "image/tiff", "image/webp"}


def _strip_query(url: str | None) -> str | None:
    return url.split("?", 1)[0] if url else url


def plain(value: str | None, limit: int = 300) -> str | None:
    """Commons extmetadata values are HTML; keep their text (verbatim apart from markup)."""
    if not value:
        return None
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()
    return (text[:limit - 1] + "…" if len(text) > limit else text) or None


def page_image(page: dict, via: str) -> Image | None:
    info = (page.get("imageinfo") or [None])[0]
    if not info or info.get("mime") not in IMAGE_MIMES:
        return None
    meta = info.get("extmetadata", {})

    def m(key):
        return meta.get(key, {}).get("value")

    return Image(
        url=_strip_query(info["url"]),
        kind="commons",
        width_px=info.get("width"),
        height_px=info.get("height"),
        license_text=m("LicenseShortName") or m("UsageTerms"),
        license_url=m("LicenseUrl"),
        source_page=_strip_query(info.get("descriptionurl")),
        source="commons",
        via=via,
        author=plain(m("Artist")),
        credit=plain(m("Credit")),
    )


def _parse(resp: dict, via: str) -> list[Image]:
    pages = resp.get("query", {}).get("pages", {})
    pages = pages.values() if isinstance(pages, dict) else pages
    return [img for p in pages if (img := page_image(p, via))]


def images_for_files(http: Http, filenames: list[str], via: str = "wikidata P18") -> list[Image]:
    out = []
    for i in range(0, len(filenames), 50):
        titles = "|".join(f"File:{f}" for f in filenames[i:i + 50])
        out += _parse(http.get_json(API, {
            "action": "query", "titles": titles, "prop": "imageinfo",
            "iiprop": IIPROP, "format": "json",
        }), via)
    return out


def fill_credits(http: Http, works) -> int:
    """Author and credit for Commons images stored before they were recorded (SPEC: public edition)."""
    todo: dict[str, list[Image]] = {}
    for w in works:
        for i in w.images:
            if i.kind == "commons" and not i.author and not i.credit:
                todo.setdefault(unquote(i.url.rsplit("/", 1)[-1]).replace("_", " "), []).append(i)
    batches, cur = [], []   # at most 50 titles, and short enough for a URL (some file names are very long)
    for n in sorted(todo):
        if cur and (len(cur) == 50 or sum(len(x) + 6 for x in cur) + len(n) > 3000):
            batches.append(cur)
            cur = []
        cur.append(n)
    batches += [cur] if cur else []
    filled = 0
    for batch in batches:
        resp = http.get_json(API, {"action": "query", "titles": "|".join(f"File:{n}" for n in batch),
                                   "prop": "imageinfo", "iiprop": IIPROP, "format": "json"})
        pages = resp.get("query", {}).get("pages", {})
        for p in (pages.values() if isinstance(pages, dict) else pages):
            img = page_image(p, "credit")
            name = p.get("title", "").removeprefix("File:")
            if img and (img.author or img.credit):
                for i in todo.get(name, []):
                    i.author, i.credit = img.author, img.credit
                    filled += 1
    return filled


def images_in_category(http: Http, category: str) -> list[Image]:
    return _parse(http.get_json(API, {
        "action": "query", "generator": "categorymembers", "gcmtitle": f"Category:{category}",
        "gcmtype": "file", "gcmlimit": MAX_CATEGORY_FILES, "prop": "imageinfo",
        "iiprop": IIPROP, "format": "json",
    }), f"commons category: {category}")


# -- search by inventory number -------------------------------------------------
# Museum photos on Commons are often not attached to the Wikidata item (no P18) but name the
# museum's inventory number in their description. Short numbers ("25") match unrelated files,
# so only distinctive numbers are searched, and a hit must also name the artist in its title.
MIN_INVENTORY_DIGITS = 5
MAX_SEARCH_HITS = 10


def distinctive_inventory(inv: str) -> bool:
    return sum(ch.isdigit() for ch in inv) >= MIN_INVENTORY_DIGITS


def _fold(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def names_artist(file_title: str, artist: str) -> bool:
    """True if the file title contains the artist's surname as a whole word (accents ignored)."""
    import re
    surname = _fold(artist.split()[-1])
    return re.search(rf"(?<![a-z]){re.escape(surname)}(?![a-z])", _fold(file_title)) is not None


def parse_search(resp: dict, inv: str, artist: str) -> list[Image]:
    pages = resp.get("query", {}).get("pages", {})
    pages = pages.values() if isinstance(pages, dict) else pages
    return [img for p in pages
            if names_artist(p.get("title", ""), artist)
            and (img := page_image(p, f"commons search: inventory {inv}"))]


def search_by_inventory(http: Http, inv: str, artist: str) -> list[Image]:
    if not distinctive_inventory(inv):
        return []
    return parse_search(http.get_json(API, {
        "action": "query", "generator": "search", "gsrnamespace": 6, "gsrsearch": f'"{inv}"',
        "gsrlimit": MAX_SEARCH_HITS, "prop": "imageinfo", "iiprop": IIPROP, "format": "json",
    }), inv, artist)
