"""Build AI requests from catalog records and turn answers into findings. No network here."""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from urllib.parse import quote

from ..match import norm, parse_years
from ..model import Status, Work
from ..site import display_image, kind

MODEL = "claude-opus-5-5"
# USD per million tokens (input, output), standard API rates as of 2026-11-03; the Batch API halves them.
PRICES = {"claude-opus-5-5": (4.00, 20.00), "claude-sonnet-5-5": (2.00, 10.00), "claude-haiku-5-5": (0.10, 0.50)}
BATCH_DISCOUNT = 0.5
EST_OUTPUT_TOKENS = 600     # JSON answer plus thinking at low effort
EST_IMAGE_TOKENS = 1600     # an image scaled to about 1.15 megapixels
CHARS_PER_TOKEN = 3.2       # rough, for a dry run without an API key (count_tokens is exact)
MAX_CANDIDATES = 6
IMAGE_WIDTH = 960           # a standard Wikimedia thumbnail step

TRIAGE_SYSTEM = """You help catalogue the works of Catalan Modernisme painters. Each request is one record found on \
Wikimedia Commons or Europeana that could not be matched automatically, plus candidate records already in the catalog.

Decide one of:
- same_as: the record shows the same physical work as one candidate (a different photo, crop or listing of it). \
Give that candidate's id.
- keep: the record is a work by the artist that is not among the candidates. Give the title, year, holder and \
medium only if the record states them (in its title, file name or description); otherwise null.
- not_a_work: the record is not a catalog work: a photograph of the artist, a room view showing several works, a \
derived or edited copy of another file, a book, a document, or a work by someone else.

Rules: use only what the record and the candidates state, and what you can see in the images if they are given. Never \
invent dates, owners or titles. Versions and studies of a subject are different works unless the size, holder or \
image shows they are the same object. When unsure between same_as and keep, choose keep and say why. Keep the reason \
to one or two sentences."""

TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["same_as", "keep", "not_a_work"]},
        "same_as_id": {"type": ["string", "null"]},
        "title": {"type": ["string", "null"]},
        "year": {"type": ["string", "null"]},
        "holder": {"type": ["string", "null"]},
        "medium": {"type": ["string", "null"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reason": {"type": "string"},
    },
    "required": ["decision", "same_as_id", "title", "year", "holder", "medium", "confidence", "reason"],
    "additionalProperties": False,
}

DESCRIBE_SYSTEM = """You write the short "about this work" text for a private art catalogue of Catalan Modernisme. \
You get one work's catalogue facts and an image of it.

Write two to four plain sentences about what the image shows: scene, figures, setting, light, palette, technique you \
can see. The catalogue already lists date, place, holder and provenance, so do not repeat them; use the facts only to \
name what you see (a sitter or a place the title gives). Never invent dates, places, owners, sitters' names, \
exhibitions or anecdotes; if the image \
is a photo of the work in a frame or a room, describe the work, not the photo. No superlatives, no opening like \
"This painting". Also list up to six things that are clearly visible."""

DESCRIBE_SCHEMA = {
    "type": "object",
    "properties": {
        "description": {"type": "string"},
        "visible": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["description", "visible"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------------------------------------
def image_url(w: Work, width: int = IMAGE_WIDTH) -> str | None:
    """A URL the API can fetch: a Commons thumbnail (or the original if smaller), or the Europeana image."""
    img = display_image(w)
    if img is None:
        return None
    if img.kind != "commons":
        return img.url
    m = re.match(r"https://upload\.wikimedia\.org/wikipedia/commons/(\w)/(\w\w)/(.+)$", img.url)
    if not m or (img.width_px or 0) <= width:
        return img.url
    name = m.group(3)
    suffix = ".jpg" if name.lower().endswith((".tif", ".tiff")) else ""
    return (f"https://upload.wikimedia.org/wikipedia/commons/thumb/{m.group(1)}/{m.group(2)}/{name}/"
            f"{width}px-{name}{suffix}")


def _facts(w: Work, masked: set[str] = frozenset()) -> dict:
    def get(name):
        return None if name in masked else getattr(w, name)
    out = {"id": w.id, "artist": w.artist, "title": get("title_original") or get("title_de"), "year": get("year"),
           "medium": get("medium"), "size_cm": get("dimensions_cm"), "holder": get("lender"),
           "kind": kind(w), "wikidata": w.wikidata_id}
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def candidates(w: Work, works: dict[str, Work], n: int = MAX_CANDIDATES) -> list[Work]:
    """Records by the same artist most likely to be the same work: title similarity, holder, year."""
    mine = [norm(t) for t in (w.title_original, w.title_de, *w.title_alt) if t]
    mine += [norm(x) for x in re.findall(r"Commons file '([^']+)'", " ".join(w.notes))]
    text = norm(" ".join(w.notes))
    yr = parse_years(w.year)
    scored = []
    for o in works.values():
        if o is w or o.artist != w.artist or o.excluded or o.id.startswith("commons-") and o.status is Status.NEEDS_REVIEW:
            continue
        titles = [norm(t) for t in (o.title_original, o.title_de) if t]
        sim = max((SequenceMatcher(None, a, b).ratio() for a in mine for b in titles), default=0.0)
        sim = max(sim, max((0.9 for t in titles if len(t) > 6 and t in text), default=0.0))
        holder = 0.15 if o.lender and w.lender and norm(o.lender.split(";")[0]) in norm(w.lender) else 0.0
        oy = parse_years(o.year)
        year = 0.1 if yr and oy and oy[0] - 1 <= yr[1] and yr[0] <= oy[1] + 1 else 0.0
        scored.append((sim + holder + year, o.id, o))
    return [o for s, _, o in sorted(scored, key=lambda x: (-x[0], x[1]))[:n] if s >= 0.45]


def _image_block(url: str) -> dict:
    return {"type": "image", "source": {"type": "url", "url": url}}


def triage_params(w: Work, works: dict[str, Work], model: str = MODEL, images: bool = False,
                  masked: set[str] = frozenset()) -> dict:
    cands = candidates(w, works)
    record = {**_facts(w, masked), "notes": [n for n in w.notes if not n.startswith("owner:")][:4]}
    payload = {"record": record, "candidates": [{**_facts(o), "has_image": display_image(o) is not None} for o in cands]}
    content: list[dict] = []
    if images:
        for label, rec in [("record", w)] + [(f"candidate {o.id}", o) for o in cands[:2]]:
            url = image_url(rec)
            if url:
                content += [{"type": "text", "text": f"Image of {label}:"}, _image_block(url)]
    content.append({"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=1)})
    return {
        "model": model, "max_tokens": 4096, "system": TRIAGE_SYSTEM,
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": TRIAGE_SCHEMA}},
        "messages": [{"role": "user", "content": content}],
    }


def describe_params(w: Work, model: str = MODEL) -> dict | None:
    url = image_url(w)
    if url is None:
        return None
    facts = {**_facts(w), "place_made": w.created_in, "style": w.movements, "genre": w.genres,
             "depicts": w.subjects, "history": [f"{h['kind']}: {h['label']}" + (f" ({h['start']})" if h.get("start") else "")
                                               for h in w.history][:6]}
    facts = {k: v for k, v in facts.items() if v not in (None, "", [])}
    return {
        "model": model, "max_tokens": 4096, "system": DESCRIBE_SYSTEM,
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": DESCRIBE_SCHEMA}},
        "messages": [{"role": "user", "content": [_image_block(url),
                                                  {"type": "text", "text": json.dumps(facts, ensure_ascii=False, indent=1)}]}],
    }


# ---------------------------------------------------------------------------------------------
def triage_pool(works: dict[str, Work]) -> list[Work]:
    """Records the pipeline could not decide: Commons and Europeana records still in review."""
    return sorted((w for w in works.values() if w.status is Status.NEEDS_REVIEW and not w.excluded
                   and w.id.startswith(("commons-", "eu-")) and not w.suggestion), key=lambda w: w.id)


def eval_pool(works: dict[str, Work]) -> list[tuple[Work, str]]:
    """Records Claude decided by hand in-session (applied llm suggestions): (record, expected decision)."""
    out = []
    for w in sorted(works.values(), key=lambda w: w.id):
        s = w.suggestion or {}
        if w.id.startswith("commons-") and s.get("applied") == "auto" and s.get("kind") in ("keep", "not_a_work"):
            out.append((w, s["kind"]))
    return out


def describe_pool(works: dict[str, Work]) -> list[Work]:
    """Works with an image and no description yet, best images first."""
    pool = [w for w in works.values() if not w.excluded and not w.description and display_image(w)
            and w.status is not Status.CONFIRMED]
    return sorted(pool, key=lambda w: (-max(display_image(w).width_px, display_image(w).height_px), w.id))


def estimate(params_list: list[dict], model: str, input_tokens: list[int] | None = None) -> dict:
    """Cost of a batch. input_tokens: exact counts (count_tokens) if available, else a character estimate."""
    if input_tokens is None:
        input_tokens = []
        for p in params_list:
            text = p["system"] + "".join(b.get("text", "") for b in p["messages"][0]["content"])
            images = sum(1 for b in p["messages"][0]["content"] if b["type"] == "image")
            input_tokens.append(int(len(text) / CHARS_PER_TOKEN) + images * EST_IMAGE_TOKENS)
    tin, tout = sum(input_tokens), EST_OUTPUT_TOKENS * len(params_list)
    pin, pout = PRICES[model]
    cost = (tin * pin + tout * pout) / 1e6 * BATCH_DISCOUNT
    return {"requests": len(params_list), "input_tokens": tin, "output_tokens_est": tout, "usd": round(cost, 3),
            "usd_per_request": round(cost / max(len(params_list), 1), 4)}


# ---------------------------------------------------------------------------------------------
def triage_finding(record_id: str, answer: dict, source_url: str, checked_at: str) -> dict:
    """An answer -> a finding with an LLM suggestion (applied automatically and flagged)."""
    reason = f"[AI triage, {answer['confidence']} confidence] {answer['reason']}"
    if answer["decision"] == "same_as" and answer.get("same_as_id"):
        suggest = {"kind": "same_as", "record": answer["same_as_id"], "reason": reason}
    elif answer["decision"] == "not_a_work":
        suggest = {"kind": "not_a_work", "reason": reason}
    else:
        fields = {"title_original": answer.get("title"), "year": answer.get("year"),
                  "lender": answer.get("holder"), "medium": answer.get("medium")}
        suggest = {"kind": "keep", "reason": reason, "set": {k: v for k, v in fields.items() if v}}
    return {"target": record_id, "source": "llm", "source_url": source_url, "checked_at": checked_at, "suggest": suggest}


def describe_finding(record_id: str, answer: dict, source_url: str, checked_at: str) -> dict:
    return {"target": record_id, "source": "llm", "source_url": source_url, "checked_at": checked_at,
            "set": {"description": answer["description"].strip()}}


def commons_page(w: Work) -> str:
    img = display_image(w)
    return (img.source_page if img and img.source_page else
            f"https://www.wikidata.org/wiki/{quote(w.wikidata_id)}" if w.wikidata_id else "https://commons.wikimedia.org/")
