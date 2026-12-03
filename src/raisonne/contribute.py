"""Inaccuracies found in our sources, kept in a form that can later be submitted back (SPEC: Contributing back).

    python -m raisonne contribute    (a step of `update`, after `check`)

Writes `data/contributions.json`: one entry per inaccuracy, addressed to where the wrong value lives
(owner, 2026-12-01: "store all inaccuracies in a format that can later be used to submit stuff. No automated
editing yet, but we should prepare the framework"):

    {key, kind, destination (wikidata | wikipedia | commons), target, target_url, field, property?,
     current (what the source says), proposed (what we think is right, or None when unknown),
     evidence: [{source, url?, text}], confidence (high | medium | low), record, artist, title,
     quickstatements? (prepared, never run), status, first_seen, last_seen}

`status` is for the owner: open, submitted, accepted, rejected; the pipeline only adds entries and marks
those no longer found `obsolete` (fixed at the source, or no longer believed). Edits to status and any
`comment` in the file are kept across runs. Nothing here edits any site.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import unquote

from . import dates
from .model import Work

PATH = Path(__file__).resolve().parents[2] / "data" / "contributions.json"
OWNER_STATUSES = {"submitted", "accepted", "rejected"}
WIKIDATA = "https://www.wikidata.org/wiki/"
DIM_PROPS = "P2048 (height) / P2049 (width)"


def _wiki_page(w: Work) -> str | None:
    return next((l["url"] for l in w.links if "wikipedia.org/wiki/" in l.get("url", "")), None)


def _commons_page(w: Work) -> str | None:
    return next((i.source_page for i in w.images if i.kind == "commons" and i.source_page), None)


def where(w: Work, source: str | None) -> tuple[str, str, str] | None:
    """(destination, target, url) of the community source a value of `w` came from; None for our own or
    institutional sources (csv, llm, museum, europeana), which are not edited by the public."""
    if source == "wikidata" and w.wikidata_id:
        return "wikidata", w.wikidata_id, WIKIDATA + w.wikidata_id
    if source == "web" and (url := _wiki_page(w)):
        return "wikipedia", unquote(url.rsplit("/wiki/", 1)[-1]).replace("_", " "), url
    if source == "commons" and (url := _commons_page(w)):
        return "commons", unquote(url.rsplit("/wiki/", 1)[-1]).replace("_", " "), url
    return None


def _qs_time(text: str | None) -> str | None:
    """A QuickStatements time for a single year, month or day; None for ranges, decades, circa."""
    d = dates.parse(text)
    if not d or d["earliest"] != d["latest"] or d["circa"] or d["precision"] not in ("day", "month", "year"):
        return None
    y, m, dd = (d["earliest"].split("-") + ["00", "00"])[:3]
    return f"+{y}-{m}-{dd}T00:00:00Z/" + {"year": "9", "month": "10", "day": "11"}[d["precision"]]


def _entry(w: Work, kind: str, dest: tuple[str, str, str], field: str, current, proposed, evidence: list[dict],
           confidence: str, prop: str | None = None, qs: list[str] | None = None) -> dict:
    # the record is part of the key: one Wikipedia list page holds many works
    e = {"key": f"{kind}:{dest[0]}:{dest[1]}:{field}:{w.id}", "kind": kind, "destination": dest[0], "target": dest[1],
         "target_url": dest[2], "field": field, "current": current, "proposed": proposed, "evidence": evidence,
         "confidence": confidence, "record": w.id, "artist": w.artist, "title": w.title_original or w.title_de}
    if prop:
        e["property"] = prop
    if qs:
        e["quickstatements"] = qs
    return e


def _date_evidence(w: Work, alt: dict) -> list[dict]:
    rep = alt.get("replaced_by") or {}
    ev = []
    if rep:
        ev.append({"source": rep.get("source"), "url": rep.get("via"), "text": rep.get("reason") or f"gives {rep.get('value')}"})
    s = w.suggestion or {}
    if s.get("reason") and not any(e["text"] == s["reason"] for e in ev):
        ev.append({"source": s.get("source"), "url": s.get("via"), "text": s["reason"]})
    for n in w.notes:
        if n.startswith("Date corrected:"):
            ev.append({"source": "pipeline", "text": n})
    ev.append({"source": "fact check", "text": f"{alt['value']} is {alt.get('rejected', 'impossible')}"})
    return ev


def collect(works: dict[str, Work], factcheck: dict) -> list[dict]:
    out = []
    live = {k: w for k, w in works.items() if not w.excluded}
    for w in live.values():
        ysrc = w.provenance.get("year", {}).get("source")
        for alt in w.year_alt:
            if alt.get("rejected"):
                # a wrong year we replaced: it still stands at its source
                if dest := where(w, alt["source"]):
                    qs = None
                    if dest[0] == "wikidata" and (new := _qs_time(w.year)) and (old := _qs_time(alt["value"])):
                        ref = (alt.get("replaced_by") or {}).get("via")
                        qs = [f"-{dest[1]}|P571|{old}",
                              f"{dest[1]}|P571|{new}" + (f'|S854|"{ref}"' if ref and ref.startswith("http") else "")]
                    out.append(_entry(w, "wrong_date", dest, "year", alt["value"], w.year, _date_evidence(w, alt),
                                      "high", "P571" if dest[0] == "wikidata" else None, qs))
            else:
                # two sources disagree and neither is impossible: worth a look, nothing to propose yet
                for src, value, other, other_src in ((ysrc, w.year, alt["value"], alt["source"]),
                                                     (alt["source"], alt["value"], w.year, ysrc)):
                    if dest := where(w, src):
                        out.append(_entry(w, "date_disagreement", dest, "year", value, None,
                                          [{"source": other_src, "url": alt.get("via") if other_src == alt["source"] else None,
                                            "text": f"{other_src} gives {other}"}], "low",
                                          "P571" if dest[0] == "wikidata" else None))
        # Wikidata items folded into this record as the same work: a merge to propose on Wikidata
        for gone in (m for m in w.merged_from if m.startswith("wd-Q")):
            q = gone[3:]
            if not w.wikidata_id or q == w.wikidata_id:
                continue
            ev = [{"source": "catalog", "text": n} for n in w.notes if q in n]
            if (w.suggestion or {}).get("reason") and q in w.suggestion["reason"]:
                ev.append({"source": w.suggestion.get("source"), "url": w.suggestion.get("via"), "text": w.suggestion["reason"]})
            ev = ev or [{"source": "catalog", "text": f"{q} was folded into {w.wikidata_id} as one work by the catalog's "
                         "near-certain duplicate rules (one inventory number in one collection with no conflicting size or "
                         "year, the same image file, or a decision): compare both items before proposing the merge"}]
            out.append(_entry(w, "duplicate_item", ("wikidata", q, WIKIDATA + q), "item", q, f"merge into {w.wikidata_id}",
                              ev, "medium"))
        if w.year and dates.parse(w.year) is None and (dest := where(w, ysrc)):
            out.append(_entry(w, "unreadable_date", dest, "year", w.year, None,
                              [{"source": "pipeline", "text": f"'{w.year}' is not a date"}], "medium",
                              "P571" if dest[0] == "wikidata" else None))
    for f in factcheck.get("works", []):
        w = live.get(f["id"])
        if not w:
            continue
        check = f["check"]
        if check in ("after_death", "too_early") and (dest := where(w, w.provenance.get("year", {}).get("source"))):
            out.append(_entry(w, "impossible_date", dest, "year", w.year, None,
                              [{"source": "fact check", "text": f["message"]}], "high",
                              "P571" if dest[0] == "wikidata" else None))
        elif check == "size" and (dest := where(w, w.provenance.get("dimensions_cm", {}).get("source"))):
            # no guess at the right size: the unit could be off by 10 or 100; the museum's page settles it
            out.append(_entry(w, "wrong_size", dest, "dimensions_cm", w.dimensions_cm, None,
                              [{"source": "fact check", "text": f["message"] + ": probably a unit error"}],
                              "medium", DIM_PROPS if dest[0] == "wikidata" else None))
        elif check == "possible_duplicate" and w.wikidata_id:
            other = live.get(f["message"].split(" as ", 1)[-1].split(" ", 1)[0])
            if other and other.wikidata_id and w.wikidata_id < other.wikidata_id:   # one entry per pair
                out.append(_entry(w, "possible_duplicate", ("wikidata", w.wikidata_id, WIKIDATA + w.wikidata_id),
                                  "item", w.wikidata_id, f"same work as {other.wikidata_id}?",
                                  [{"source": "fact check", "text": f["message"].replace(other.id, other.wikidata_id)}],
                                  "low"))
        elif check in ("shared_image", "image_names_other"):
            img = next((i for i in w.images if i.via == "wikidata P18"), None)
            name = f["message"].split(" ", 1)[0] if check == "shared_image" else f["message"].split()[2]
            if img and w.wikidata_id and unquote(name).replace(" ", "_") in unquote(img.url).replace(" ", "_"):
                out.append(_entry(w, "wrong_image", ("wikidata", w.wikidata_id, WIKIDATA + w.wikidata_id), "image",
                                  unquote(name), None, [{"source": "fact check", "text": f["message"]}], "medium", "P18"))
    for a in factcheck.get("artists", []) + factcheck.get("sources", []):
        urls = a.get("sources") or []
        dest = ("wikipedia", urls[0].rsplit("/wiki/", 1)[-1], urls[0]) if urls else ("wikidata", a["artist"], None)
        out.append({"key": f"painter:{dest[0]}:{a['artist']}:{a['field']}", "kind": "painter_disagreement",
                    "destination": dest[0], "target": dest[1], "target_url": dest[2], "field": a["field"],
                    "current": None, "proposed": None,
                    "evidence": [{"source": a.get("source", "wikidata"), "url": u, "text": a["message"]} for u in urls]
                    or [{"source": "wikidata", "text": a["message"]}],
                    "confidence": "low", "record": None, "artist": a["artist"], "title": None})
    seen, uniq = set(), []
    for e in out:
        if e["key"] not in seen:
            seen.add(e["key"])
            uniq.append(e)
    return uniq


def _nums(values) -> set[str]:
    """Catalogue numbers compared without formatting: "97/129" and "129, 97" are one pair, "0873" is 873,
    "888r" and "236recto" are 888 and 236 (recto/verso marks). Letters that make another number (269a) stay."""
    out = set()
    for v in values:
        for part in re.split(r"[&,/;]|\s+and\s+", str(v)):
            p = re.sub(r"(?:recto|verso|[rv])$", "", part.replace(" ", "").lower()).lstrip("0")
            if p:
                out.add(p)
    return out


def number_disagreements(http, works: dict[str, Work], artists: dict[str, dict]) -> list[dict]:
    """Rows of an artist's Wikipedia lists whose image file is on exactly one record, a Wikidata item that
    numbers the same catalogue differently: either a number is wrong (on the list or on Wikidata) or the row
    shows another work's image (a list illustrating a drawing with the painting); the catalogue settles it. One entry per side, low confidence. The list pages and Wikidata's numbers are read
    through the cache, as discovery reads them."""
    from . import wikidata
    from .discover.wikipedia_list import parse_rows, wikitext
    out = []
    for artist, info in artists.items():
        cats = info.get("catalogues") or []
        codes = [c["code"] for c in cats]
        if not info.get("wikipedia_lists") or not codes or not info.get("wikidata_id"):
            continue
        wd_nums = wikidata.catalogue_numbers(http, info["wikidata_id"], cats)
        by_file: dict[str, list[Work]] = {}
        for w in works.values():
            if w.artist == artist and not w.excluded and w.wikidata_id:
                for i in w.images:
                    if i.kind == "commons":
                        by_file.setdefault(unquote(i.url.rsplit("/", 1)[-1]).replace("_", " ").lower(), []).append(w)
        for entry in info["wikipedia_lists"]:
            page, code, slash = (entry, None, None) if isinstance(entry, str) else \
                (entry["page"], entry.get("code"), entry.get("slash"))
            title, text = wikitext(http, page)
            url = "https://en.wikipedia.org/wiki/" + title.replace(" ", "_")
            for r in parse_rows(text, code, codes, slash):
                recs = list({w.id: w for w in by_file.get((r["file"] or "").replace("_", " ").lower(), [])}.values())
                if len(recs) != 1:
                    continue
                w = recs[0]
                for c in codes:
                    listed = _nums(r["numbers"].get(c, []))
                    wd = _nums(wd_nums.get(w.wikidata_id, {}).get(c, []))
                    if not listed or not wd or listed & wd:
                        continue
                    lv, wv = ", ".join(sorted(listed)), ", ".join(sorted(wd))
                    for dest, current, other in (
                            (("wikidata", w.wikidata_id, WIKIDATA + w.wikidata_id), wv, f"the Wikipedia list ({title}) gives {c} {lv} to the row with the same image"),
                            (("wikipedia", title, url), lv, f"Wikidata {w.wikidata_id}, which shows the same image, gives {c} {wv}")):
                        out.append(_entry(w, "number_disagreement", dest, f"catalogue {c}", current, None,
                                          [{"source": "wikipedia" if dest[0] == "wikidata" else "wikidata",
                                            "url": url if dest[0] == "wikidata" else WIKIDATA + w.wikidata_id,
                                            "text": other + ": either one number is wrong or the list row shows "
                                                    "another work's image; the catalogue settles it"}],
                                          "low", "P528 (with P972)" if dest[0] == "wikidata" else None))
    return out


def merge(found: list[dict], previous: list[dict], today: str | None = None) -> list[dict]:
    """Keep the owner's status and comments; new entries are open; entries no longer found become obsolete."""
    today = today or date.today().isoformat()
    prev = {e["key"]: e for e in previous}
    out = []
    for e in found:
        p = prev.pop(e["key"], {})
        status = p.get("status") if p.get("status") in OWNER_STATUSES else "open"
        out.append({**e, "status": status, "first_seen": p.get("first_seen", today), "last_seen": today,
                    **({"comment": p["comment"]} if p.get("comment") else {})})
    for p in prev.values():
        if p.get("status") != "obsolete" and p.get("status") not in ("accepted", "rejected"):
            p = {**p, "status": "obsolete"}
        out.append(p)
    return sorted(out, key=lambda e: (e["destination"], e["kind"], e["target"] or ""))


def load(path: Path = PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")).get("items", []) if path.exists() else []


def save(items: list[dict], path: Path = PATH) -> None:
    note = ("Inaccuracies found in our sources, addressed to where the wrong value lives, for submitting back "
            "(SPEC: Contributing back). status: open | submitted | accepted | rejected (set by the owner) | obsolete "
            "(no longer found). quickstatements lines are prepared, never run. Nothing here edits any site.")
    path.write_text(json.dumps({"_note": note, "generated": date.today().isoformat(), "items": items},
                               ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def summary(items: list[dict]) -> dict:
    out: dict[str, dict[str, int]] = {}
    for e in items:
        if e["status"] != "obsolete":
            out.setdefault(e["destination"], {}).setdefault(e["kind"], 0)
            out[e["destination"]][e["kind"]] += 1
    return out
