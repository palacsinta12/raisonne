"""Dates of works (SPEC: Dates).

A record keeps two things:
- `year`: the date as text, written as the source writes it ("1880", "c. 1903", "1885–87", "1890s", "1926?").
  It is what the explorer shows and what fact checks and matching read.
- `date`: the same date structured, {earliest, latest, precision, circa, uncertain}. earliest/latest are ISO
  prefixes at the precision ("1880", "1888-07", "1880-02-02"); precision is day, month, year, decade or
  century. It is derived from `year` by `parse`, except that a day or month date stated by Wikidata or
  Commons is kept when it falls inside `year`.
- `year_alt`: other sources' years that disagree with `year` ({value, source, checked_at, via?, reason?,
  rejected?}). A year that the fact check finds impossible (before the painter could paint, after their
  death) is replaced by an alternative that is possible; the replaced value stays in `year_alt` marked
  `rejected`, so a re-run of its source does not bring it back.

Parsing happens here only: `match.parse_years` is a thin wrapper.
"""
from __future__ import annotations

import re

from .model import Work, now_iso

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], 1)}
CIRCA = re.compile(r"(?:^|[\s(])(?:um|ca\.?|c\.|circa|hacia|cap a|vers|environ|around|about)\s*\d", re.I)
CENTURY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th) century\b", re.I)
QUARTER = re.compile(r"\b(first|second|third|fourth|last) quarter of the\b", re.I)
MIN_AGE = 8   # the same rule as the fact check: a painter dates nothing before this age


def _date(precision: str, lo: str, hi: str, text: str, circa: bool | None = None) -> dict:
    return {"earliest": lo, "latest": hi, "precision": precision,
            "circa": bool(CIRCA.search(text)) if circa is None else circa, "uncertain": "?" in text}


def parse(text: str | None) -> dict | None:
    """'1880' | '2 February 1880' | '1880-02-02' | 'c. 1903' | '1885–87' | '1901/02' | '1918, 1923-1924' |
    '1890s' | '192-?' | '19th century' | 'First quarter of the 20th century' -> structured date, or None."""
    if not text or not text.strip():
        return None
    t = text.strip()
    # "1880-02-02" is a day; "1888-07" a month only when it cannot be a range ("1901-02" is 1901–1902)
    if (m := re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", t)) and 1 <= int(m.group(2)) <= 12 \
            and (m.group(3) or int(m.group(1)[:2] + m.group(2)) < int(m.group(1))):
        return from_iso(t)
    names = "|".join(MONTHS)
    # "2 February 1880", "March-April 1885", "December 1884-May 1885": every month, a month without a year
    # taking the next year written; the date runs from the earliest to the latest
    found = [list(m.groups()) for m in re.finditer(rf"\b(?:(\d{{1,2}})\s+)?({names})\b(?:,?\s+(\d{{4}}))?", t, re.I)]
    if found and found[-1][2]:
        for i in range(len(found) - 2, -1, -1):
            found[i][2] = found[i][2] or found[i + 1][2]
        isos = sorted(f"{y}-{MONTHS[mo.lower()]:02d}" + (f"-{int(d):02d}" if d else "") for d, mo, y in found)
        day = all(d for d, _, _ in found)
        lo, hi = (isos[0], isos[-1]) if day else (isos[0][:7], isos[-1][:7])
        return _date("day" if day else "month", lo, hi, t)
    if c := CENTURY.search(t):
        n = int(c.group(1))
        lo, hi = (n - 1) * 100 + 1, n * 100
        if q := QUARTER.search(t):
            k = {"first": 0, "second": 1, "third": 2, "fourth": 3, "last": 3}[q.group(1).lower()]
            lo, hi = lo + 25 * k, lo + 25 * k + 24
        return _date("century", str(lo), str(hi), t)
    if d := re.search(r"\b(\d{3})(?:0s\b|-\?)", t):   # "1890s", "192-?" (a decade, uncertain)
        return _date("decade", d.group(1) + "0", d.group(1) + "9", t)
    years = []
    for m in re.finditer(r"(\d{4})(?:\s*[/–-]\s*(\d{2,4})(?!\d))?", t):
        a = int(m.group(1))
        b = m.group(2)
        b = a if b is None else int(m.group(1)[: 4 - len(b)] + b)
        years += [a, b]
    if not years:
        return None
    return _date("year", str(min(years)), str(max(years)), t)


def from_iso(iso: str) -> dict | None:
    """A date a source states in ISO form at month or day precision ("1888-07", "1880-02-02")."""
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", iso or "")
    if not m or not 1 <= int(m.group(2)) <= 12 or (m.group(3) and not 1 <= int(m.group(3)) <= 31):
        return None
    return {"earliest": iso, "latest": iso, "precision": "day" if m.group(3) else "month", "circa": False,
            "uncertain": False}


def span(text: str | None) -> tuple[int, int] | None:
    """Years covered by a date text; circa widens it by a year on each side (used to compare dates)."""
    d = parse(text)
    if not d:
        return None
    a, b = int(d["earliest"][:4]), int(d["latest"][:4])
    return (a - 1, b + 1) if d["circa"] else (a, b)


def disagree(a: str | None, b: str | None) -> bool:
    """True when two date texts cannot describe the same date (their spans do not overlap)."""
    x, y = span(a), span(b)
    return bool(x and y and (x[1] < y[0] or y[1] < x[0]))


def add_alt(w: Work, value: str, source: str, via: str | None = None, reason: str | None = None) -> bool:
    """Keep another source's year that disagrees with the record's (never the same value twice)."""
    if not value or any(a["value"] == value and a["source"] == source for a in w.year_alt):
        return False
    alt = {"value": value, "source": source, "checked_at": now_iso()}
    if via:
        alt["via"] = via
    if reason:
        alt["reason"] = reason
    w.year_alt.append(alt)
    return True


def is_rejected(w: Work, value: str | None) -> bool:
    return any(a.get("rejected") and a["value"] == value for a in w.year_alt)


def possible(text: str | None, life: tuple[int | None, int | None]) -> bool | None:
    """Whether a date fits the painter's life (None when either is unknown). The fact check's rule."""
    r = span(text)
    born, died = life
    if not r or not (born or died):
        return None
    return not ((died and r[0] > died + 1) or (born and r[1] < born + MIN_AGE))


def life_of(profiles: dict[str, dict]) -> dict[str, tuple[int | None, int | None]]:
    """Painter -> (born, died) from data/artist_profiles.json."""
    return {name: tuple(int(p[k]) if str(p.get(k) or "").isdigit() else None for k in ("born", "died"))
            for name, p in profiles.items()}


def apply(works: dict[str, Work], life_of: dict[str, tuple[int | None, int | None]]) -> dict[str, int]:
    """Before the fact check: replace impossible years by a possible alternative, then (re)derive `date`."""
    log = {"corrected": 0, "dated": 0, "not_understood": 0}
    for w in works.values():
        if w.excluded or w.status.value == "confirmed":
            continue
        life = life_of.get(w.artist, (None, None))
        if w.year and possible(w.year, life) is False:
            good = [a for a in w.year_alt if not a.get("rejected") and possible(a["value"], life)]
            vals = {a["value"] for a in good}
            if len(vals) == 1:   # one possible value, however many sources state it
                alt = sorted(good, key=lambda a: a["source"] != "commons")[0]
                old, old_src = w.year, w.provenance.get("year", {}).get("source") or "csv"
                w.year_alt = [a for a in w.year_alt if a["value"] != alt["value"]]
                w.year_alt.append({"value": old, "source": old_src, "checked_at": now_iso(),
                                   "rejected": f"impossible for {w.artist} ({life[0]}–{life[1]})",
                                   # the evidence, for contributing the correction back (contribute.py)
                                   "replaced_by": {k: alt[k] for k in ("value", "source", "via", "reason") if alt.get(k)}})
                w.set("year", alt["value"], alt["source"])
                w.date = None
                note = f"Date corrected: {old!r} ({old_src}) is impossible; {alt['value']!r} from {alt['source']}" \
                       + (f" ({alt['via']})" if alt.get("via") else "") + "."
                if note not in w.notes:
                    w.notes.append(note)
                log["corrected"] += 1
        d = parse(w.year)
        if not d:
            w.date = None
            if w.year and (n := f"Date not understood: {w.year!r}") not in w.notes:
                w.notes.append(n)
                log["not_understood"] += 1
            continue
        # a day/month date a source stated (it carries `source`) is kept; one derived from text is re-derived
        keep = w.date and w.date.get("source") and \
            d["earliest"] <= w.date["earliest"][: len(d["earliest"])] <= d["latest"]
        if not keep and w.date != d:
            w.date = d
            log["dated"] += 1
    return log


def precise(iso: str | None, source: str, w: Work) -> bool:
    """Store a day or month date stated by a source when it falls inside the record's year."""
    d = from_iso(iso)
    if not d or w.status.value == "confirmed":
        return False
    y = parse(w.year)
    if y and not (y["earliest"] <= d["earliest"][:4] <= y["latest"][:4]):
        return False
    if w.date == {**d, "source": source}:
        return False
    w.date = {**d, "source": source}
    return True


def display(w_year: str | None, date: dict | None) -> str | None:
    """'2 February 1880' when a day or month is known, otherwise the year text."""
    if date and date.get("precision") in ("day", "month") and date["earliest"] == date["latest"]:
        parts = date["earliest"].split("-")
        month = list(MONTHS)[int(parts[1]) - 1].capitalize()
        return f"{int(parts[2])} {month} {parts[0]}" if len(parts) == 3 else f"{month} {parts[0]}"
    return w_year
