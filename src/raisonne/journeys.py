"""Journeys for the explorer map (SPEC: Places view, step 3).

Two kinds:
- guided journeys: data files `collections/<id>/journeys/*.json`, written stop by stop (place, years, a short
  text, which works). Texts written by Claude carry `text_source: "llm"` and their sources, and the explorer
  labels them as AI-written. A stop picks its works with a filter (artists, places, lens, years) and/or ids.
- painter journeys: generated from the data, one per painter with enough places: the places where their dated
  works were painted, in order of time, plus where they were born, lived, worked and died (Wikidata).
  Their texts are counts and dates only.

Stop text may use {count} (works at the stop) and {years} (their year span).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
MIN_STOPS = 3
MAX_STOPS = 14
LIFE = {"born": "Born here", "lived": "Lived here", "worked": "Worked here", "died": "Died here"}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("’", "'")).strip().casefold()


def load_guided(collection_id: str, root: Path = ROOT) -> list[dict]:
    d = root / "collections" / collection_id / "journeys"
    js = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(d.glob("*.json"))] if d.is_dir() else []
    return sorted(js, key=lambda j: (j.get("order", 999), j["id"]))


def _span(years: list[int]) -> str:
    if not years:
        return ""
    lo, hi = min(years), max(years)
    return str(lo) if lo == hi else f"{lo}–{hi}"


def _rank(e: dict) -> tuple:
    tiers = {"excellent": 0, "good": 1, "basic": 2}
    return (tiers.get((e.get("img") or {}).get("tier"), 3) if e.get("img") else 9, e.get("yr") or 9999)


def resolve_guided(j: dict, entries: list[dict], artists: list[dict], place_list: list[dict],
                   place_index: dict[str, int], all_places: list[dict]) -> tuple[dict | None, list[str]]:
    """A guided journey with place indexes and work ids filled in; problems are returned, not raised."""
    problems = []
    a_index = {a["name"]: i for i, a in enumerate(artists)}
    by_name: dict[str, dict] = {}
    for p in all_places:
        for n in [p["id"], p["name"], *p.get("aliases", [])]:
            by_name.setdefault(_norm(n), p)

    def idx(ref: str) -> int | None:
        p = by_name.get(_norm(ref))
        if not p:
            return None
        if p["id"] not in place_index:   # a place no work uses yet: add it to the exported list
            place_index[p["id"]] = len(place_list)
            place_list.append({"id": p["id"], "n": p["name"], "k": p["kind"], "c": p.get("city"), "lat": p["lat"],
                               "lon": p["lon"], "llm": any(v.get("source") == "llm" for v in p.get("provenance", {}).values())})
        return place_index[p["id"]]

    stops = []
    for k, s in enumerate(j.get("stops", [])):
        p = idx(s["place"])
        if p is None:
            problems.append(f"{j['id']} stop {k + 1}: unknown place {s['place']!r}")
            continue
        f = s.get("works") or {}
        ids = list(f.get("ids", []))
        if f.get("places") or f.get("artists"):
            want_a = {a_index[a] for a in f.get("artists", []) if a in a_index}
            want_p = {i for r in f.get("places", [s["place"]]) if (i := idx(r)) is not None}
            key = "ph" if f.get("lens") == "held" else "pm"
            lo, hi = f.get("from"), f.get("to")
            for e in entries:
                if (not want_a or e["a"] in want_a) and e.get(key) in want_p and \
                        (lo is None or (e.get("yr") or 0) >= lo) and (hi is None or (e.get("yr") or 9999) <= hi):
                    ids.append(e["id"])
        by_id = {e["id"]: e for e in entries}
        works = sorted(dict.fromkeys(i for i in ids if i in by_id), key=lambda i: _rank(by_id[i]))
        years = [by_id[i]["yr"] for i in works if by_id[i].get("yr")]
        text = (s.get("text") or "").replace("{count}", f"{len(works):,}").replace("{years}", _span(years))
        stops.append({"p": p, "title": s.get("title") or place_list[p]["n"], "years": s.get("years") or _span(years),
                      "text": text, "w": works, "lens": "held" if f.get("lens") == "held" else "made",
                      "zoom": s.get("zoom")})
    if len(stops) < 2:
        problems.append(f"{j['id']}: fewer than two usable stops")
        return None, problems
    return {"id": j["id"], "kind": "guided", "title": j["title"], "subtitle": j.get("subtitle", ""),
            "a": a_index.get(j.get("artist"), -1), "src": j.get("text_source", "llm"), "sources": j.get("sources", []),
            "stops": stops}, problems


def painter_journey(i: int, artist: dict, entries: list[dict], place_list: list[dict]) -> dict | None:
    """Where one painter's dated works were painted, in time order, with their life's places."""
    mine = [e for e in entries if e["a"] == i and e.get("pm") is not None]
    by_place: dict[int, list[dict]] = {}
    for e in mine:
        by_place.setdefault(e["pm"], []).append(e)
    stops = {}
    for p, ws in by_place.items():
        years = [e["yr"] for e in ws if e.get("yr")]
        if not years:
            continue
        stops[p] = {"p": p, "when": median(years), "years": _span(years), "w": [e["id"] for e in sorted(ws, key=_rank)],
                    "life": [], "n": len(ws)}
    ends = {}   # birth and death are stops of their own, first and last (Wikidata may list two: keep the first)
    for r in artist.get("places", []):
        y = int(r["start"]) if r.get("start") and str(r["start"]).isdigit() else None
        if r["kind"] in ("born", "died"):
            if y is not None and r["kind"] not in ends:
                ends[r["kind"]] = {"p": r["p"], "when": y - .5 if r["kind"] == "born" else y + .5, "years": str(y),
                                   "w": [], "life": [(r["kind"], y)], "n": 0}
            continue
        s = stops.get(r["p"])
        if s is None:
            if y is None:
                continue
            s = stops[r["p"]] = {"p": r["p"], "when": y, "years": str(y), "w": [], "life": [], "n": 0}
        s["life"].append((r["kind"], y))
    if len(stops) + len(ends) < MIN_STOPS:
        return None
    chosen = sorted(stops.values(), key=lambda s: (-(s["n"] + 1000 * bool(s["life"])), s["when"]))[:MAX_STOPS - len(ends)]
    chosen += list(ends.values())
    out = []
    for s in sorted(chosen, key=lambda s: s["when"]):
        bits = [f"{LIFE[k]}{f', {y}' if y else ''}." for k, y in sorted(set(s["life"]), key=lambda x: list(LIFE).index(x[0]))]
        if s["n"]:
            bits.append(f"{s['n']} {'work' if s['n'] == 1 else 'works'} in the catalog painted here"
                        f"{', ' + s['years'] if s['years'] else ''}.")
        out.append({"p": s["p"], "title": place_list[s["p"]]["n"], "years": s["years"], "text": " ".join(bits),
                    "w": s["w"], "lens": "made", "zoom": None})
    return {"id": f"painter-{i}", "kind": "painter", "title": f"Follow {artist['name']}",
            "subtitle": f"{len(out)} places, in the order of the works painted there", "a": i, "src": "data",
            "sources": [], "stops": out}


def build(collection_id: str, entries: list[dict], artists: list[dict], place_list: list[dict],
          place_index: dict[str, int], all_places: list[dict], root: Path = ROOT) -> tuple[list[dict], list[str]]:
    out, problems = [], []
    for j in load_guided(collection_id, root):
        r, p = resolve_guided(j, entries, artists, place_list, place_index, all_places)
        problems += p
        if r:
            out.append(r)
    for i, a in enumerate(artists):
        pj = painter_journey(i, a, entries, place_list)
        if pj:
            out.append(pj)
    by_id, used = {e["id"]: e for e in entries}, set()
    for j in out:   # a cover per journey: its best image not already used by another journey
        pool = sorted((i for s in j["stops"] for i in s["w"] if by_id[i].get("img")), key=lambda i: _rank(by_id[i]))
        j["cover"] = next((i for i in pool if i not in used), pool[0] if pool else None)
        used.add(j["cover"])
    return out, problems
