"""Match a catalog record to Wikidata candidates (SPEC: Cataloging pipeline).

Auto-accept only when exactly one candidate is "strong" (SPEC "near-certain"). Candidates come
from the artist's own Wikidata work list, so the artist always agrees. A candidate is strong if
  * its title matches a Wikidata label exactly (normalized), its year or dimensions agree, and
    its dimensions do not conflict (both known and different: e.g. a study vs the painting), or
  * its holding collection, dimensions and year all agree (whatever the title: titles are often
    in another language, e.g. German exhibition titles vs Catalan labels).
Two or more strong candidates (e.g. duplicate Wikidata items) or none: needs_review, with ranked
candidates kept for the reviewer.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from .model import Status, Work

DIM_TOLERANCE_CM = 1.0
MIN_CANDIDATE_SCORE = 0.35
MAX_CANDIDATES = 5


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\(.*?\)", " ", s)  # drop parenthetical translations / notes
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def parse_years(text: str | None) -> tuple[int, int] | None:
    """'1907' -> (1907,1907); '1901/02' -> (1901,1902); 'um 1914' -> (1913,1915); '1890s' -> (1890,1899);
    '20th century' -> (1901,2000). The parser is dates.parse (SPEC: Dates)."""
    from .dates import span
    return span(text)


def parse_dims(text: str | None) -> tuple[float, float] | None:
    if not text:
        return None
    nums = re.findall(r"\d+(?:[.,]\d+)?", text)
    if len(nums) < 2:
        return None
    return float(nums[0].replace(",", ".")), float(nums[1].replace(",", "."))


def my_titles(work: Work) -> list[str]:
    return [norm(t) for t in (work.title_de, work.title_original, *work.title_alt) if t]


def title_exact(work: Work, cand: dict) -> bool:
    mine = set(my_titles(work))
    return any(norm(l) in mine for l in cand["labels"].values())


def title_similarity(work: Work, cand: dict) -> float:
    mine = my_titles(work)
    labels = [norm(l) for l in cand["labels"].values()]
    return max((SequenceMatcher(None, a, b).ratio() for a in mine for b in labels), default=0.0)


def year_agrees(work: Work, cand: dict) -> bool:
    rng = parse_years(work.year)
    return bool(rng) and any(rng[0] <= y <= rng[1] for y in cand["years"])


def dims_agree(work: Work, cand: dict) -> bool:
    d = parse_dims(work.dimensions_cm)
    return bool(d) and any(
        abs(d[0] - h) <= DIM_TOLERANCE_CM and abs(d[1] - w) <= DIM_TOLERANCE_CM
        for h, w in cand["dims_cm"]
    )


def dims_conflict(work: Work, cand: dict) -> bool:
    return bool(parse_dims(work.dimensions_cm)) and bool(cand["dims_cm"]) and not dims_agree(work, cand)


def lender_agrees(work: Work, cand: dict) -> bool:
    if not work.lender:
        return False
    lender = norm(work.lender)
    return any(norm(c) and (norm(c) in lender or lender in norm(c)) for c in cand["collections"])


def score(work: Work, cand: dict) -> dict:
    t_exact = title_exact(work, cand)
    t_sim = 1.0 if t_exact else title_similarity(work, cand)
    y, d, l = year_agrees(work, cand), dims_agree(work, cand), lender_agrees(work, cand)
    total = 0.35 * t_sim + 0.2 * y + 0.3 * d + 0.15 * l
    reasons = [r for r, ok in (("title exact", t_exact), ("year", y), ("dimensions", d), ("lender", l)) if ok]
    if not t_exact:
        reasons.insert(0, f"title similarity {t_sim:.2f}")
    return {
        "wikidata_id": cand["wikidata_id"],
        "score": round(total, 3),
        "title_exact": t_exact,
        "year": y,
        "dimensions": d,
        "lender": l,
        "dims_conflict": dims_conflict(work, cand),
        "reasons": reasons,
        "labels": cand["labels"],
        "image_files": cand.get("images", []),
        "source": "wikidata",
    }


def is_strong(s: dict) -> bool:
    by_title = s["title_exact"] and (s["year"] or s["dimensions"]) and not s.get("dims_conflict")
    by_object = s["lender"] and s["dimensions"] and s["year"]
    return bool(by_title or by_object)


def match_work(work: Work, candidates: list[dict]) -> None:
    """Rank candidates, store the top ones on the record, and set status."""
    if work.status is Status.CONFIRMED:
        return
    scored = sorted((score(work, c) for c in candidates), key=lambda s: -s["score"])
    work.match_candidates = [s for s in scored if s["score"] >= MIN_CANDIDATE_SCORE][:MAX_CANDIDATES]

    strong = [s for s in scored if is_strong(s)]
    if len(strong) == 1:
        work.set("wikidata_id", strong[0]["wikidata_id"], "wikidata")
        work.set_status(Status.AUTO_ACCEPTED)
    elif not strong and work.status is Status.AUTO_ACCEPTED and not work.wikidata_id:
        pass  # accepted as a work of its own (no Wikidata item): having no match is expected
    else:
        work.set_status(Status.NEEDS_REVIEW)


def catalogue_numbers_agree(work: Work, other: Work | None) -> bool:
    """False when both records hold numbers in the same catalogue raisonné and none of them is shared: two
    Van Gogh Museum drawings with JH 371 and JH 489 are never the same item."""
    if other is None:
        return True
    shared = set(work.catalogue_numbers) & set(other.catalogue_numbers)
    return not any(set(work.catalogue_numbers[c]).isdisjoint(other.catalogue_numbers[c]) for c in shared)
