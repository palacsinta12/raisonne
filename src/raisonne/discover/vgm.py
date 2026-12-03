"""Van Gogh Museum collection pages (SPEC: Completeness against catalogues raisonnés; source approved 2026-11-21).

Object pages (https://www.vangoghmuseum.nl/en/collection/<object number>) are server-rendered and give the
title, "Vincent van Gogh (1853 - 1890), <place>, <date>", the medium and size, and the F and JH numbers.
robots.txt allows all. The pages are walked by object number (paintings s0001V1962.., drawings d0001V1962..);
a missing number is a 404 and is skipped.

- a record that already links to the object page gets its F/JH numbers (source museum);
- an object whose numbers no record holds becomes a `vgm-...` record (source museum). It waits in needs_review
  so that it is checked against records without a number before it is accepted.
Images are not copied: the page is stored as the lender link.
"""
from __future__ import annotations

import html
import re

from ..http import Http
from ..model import Status, Work

BASE = "https://www.vangoghmuseum.nl/en/collection/"
RANGES = (("s", 1, 260), ("d", 1, 800))
ARTIST = "Vincent van Gogh"


def object_numbers(ranges=RANGES) -> list[str]:
    return [f"{p}{n:04d}V1962" for p, a, b in ranges for n in range(a, b + 1)]


def _text(page: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", " | ", t))
    return re.sub(r"(\s*\|\s*)+", " | ", re.sub(r"\s+", " ", t))


def parse_object(page: str) -> dict | None:
    """{title, place, date, medium, size, numbers: {F: [..], JH: [..]}, artist} or None if not an object page."""
    x = _text(page)
    if "Object data" not in x:
        return None
    m = re.search(r"\| ([^|]+) \| ([A-Z][^|(]+?) \(\d{4} - \d{4}\), ([^|]+?) \| ([^|]+?) \| (?:Credits|Object data)", x)
    if not m:
        return None
    title, artist, where_when, med = (s.strip() for s in m.groups())
    place, _, date = where_when.rpartition(", ")
    size = re.search(r"Dimensions \| (\d+(?:\.\d+)?) cm x (\d+(?:\.\d+)?) cm", x)
    numbers = {}
    for code in ("F", "JH"):
        n = re.search(rf"{code}-number \| {code}0*(\d+[A-Za-z]?)", x)
        if n:
            numbers[code] = [n.group(1)]
    medium = re.sub(r",\s*\d+(?:\.\d+)? cm x \d+(?:\.\d+)? cm.*$", "", med).strip(" ,")
    return {"title": html.unescape(title), "artist": artist, "place": place or None, "date": date or where_when,
            "medium": medium or None, "size": f"{size.group(1)} x {size.group(2)}" if size else None, "numbers": numbers}


def discover(http: Http, works: dict[str, Work], collection: str, numbers: list[str] | None = None) -> tuple[list[Work], int]:
    """(new records, number of existing records given F/JH numbers)."""
    by_inv = {}
    for w in works.values():
        for link in w.links:
            m = re.search(r"vangoghmuseum\.nl/\w+/collect\w*/(\w+)", link.get("url", ""))
            if m:
                by_inv.setdefault(m.group(1), w)
    held = {c: {n for w in works.values() if w.artist == ARTIST and not w.excluded for n in w.catalogue_numbers.get(c, [])}
            for c in ("F", "JH")}
    new, numbered = [], 0
    for inv in numbers or object_numbers():
        url = BASE + inv
        try:
            page = http.get_text(url, check_robots=True)
        except Exception:   # noqa: BLE001 - an unused object number is a 404
            continue
        o = parse_object(page)
        if not o or o["artist"] != ARTIST or not o["numbers"]:
            continue
        w = by_inv.get(inv)
        if w is not None:
            if not w.catalogue_numbers.get("JH") and w.status is not Status.CONFIRMED:
                merged = {**w.catalogue_numbers, **o["numbers"]}
                w.set("catalogue_numbers", merged, "museum")
                numbered += 1
            continue
        if any(set(o["numbers"].get(c, [])) & held[c] for c in ("F", "JH")):
            continue
        r = Work(id=f"vgm-{inv.lower()}", artist=ARTIST, collections=[collection])
        for name, value in (("title_original", o["title"]), ("year", o["date"]), ("medium", o["medium"]),
                            ("dimensions_cm", o["size"]), ("lender", "Van Gogh Museum, Amsterdam"), ("created_in", o["place"])):
            if value:
                r.set(name, value, "museum")
        r.catalogue_numbers = o["numbers"]
        r.add_link({"url": url, "kind": "lender_page", "source": "museum", "via": f"museum: {url}"})
        r.notes.append(f"Van Gogh Museum object {inv}: " + ", ".join(f"{c} {n[0]}" for c, n in o["numbers"].items()) + f" [{url}]")
        r.set_status(Status.NEEDS_REVIEW)
        new.append(r)
        for c, ns in o["numbers"].items():
            held[c].update(ns)
    return new, numbered
