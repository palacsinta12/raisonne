"""Catalog record model (see SPEC.md, Data model)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from enum import Enum

SOURCES = {
    "csv", "wikidata", "commons", "europeana", "museum", "audio_tour", "web", "llm", "human",
}
NO_SOURCE = "no high-res source known"


class Status(str, Enum):
    AUTO_ACCEPTED = "auto_accepted"
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"


class ConfirmationNotAllowed(Exception):
    """Raised when code (not a person via review.py) tries to confirm a record."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Image:
    url: str
    kind: str  # commons, museum, europeana, iiif, web
    width_px: int | None = None
    height_px: int | None = None
    license_text: str | None = None  # verbatim from the source, never inferred
    license_url: str | None = None
    iiif_manifest: str | None = None
    source_page: str | None = None
    source: str = "commons"
    via: str | None = None  # how it was found, e.g. "wikidata P18", "commons category"
    author: str | None = None  # photographer/author as the source states it (Commons "Artist"), plain text
    credit: str | None = None  # credit line as the source states it (Commons "Credit", Europeana data provider)


@dataclass
class Work:
    id: str
    artist: str | None = None
    title_de: str | None = None
    title_original: str | None = None
    title_alt: list[str] = field(default_factory=list)  # other titles/translations from sources
    year: str | None = None
    # The date structured (dates.py): {earliest, latest, precision, circa, uncertain[, source]}; derived from
    # `year`, or a day/month date stated by Wikidata or Commons that falls inside it.
    date: dict | None = None
    # Other sources' years that disagree with `year`: [{value, source, checked_at, via?, reason?, rejected?}]
    year_alt: list[dict] = field(default_factory=list)
    medium: str | None = None
    dimensions_cm: str | None = None
    lender: str | None = None
    collections: list[str] = field(default_factory=list)
    exhibited_in: str | None = None
    wikidata_id: str | None = None
    match_candidates: list[dict] = field(default_factory=list)
    images: list[Image] = field(default_factory=list)
    links: list[dict] = field(default_factory=list)  # pages about the work (link-only, not fetched)
    image_note: str | None = None  # e.g. NO_SOURCE
    copyright_note: str | None = None
    notes: list[str] = field(default_factory=list)  # reviewer hints from searches; not data
    excluded: str | None = None  # set by a person: why this record is not a catalog work (duplicate, not an artwork...)
    merged_from: list[str] = field(default_factory=list)  # ids folded into this record
    # A suggested decision (source llm/web): {"kind": same_as|keep|not_a_work, "wikidata_id"?,
    # "record"?, "set"?, "reason", "source", "via", "applied"?}. LLM ones are applied automatically
    # and flagged (applied: "auto"); web ones wait for the owner (see suggestions.py).
    suggestion: dict | None = None
    # Context for the explorer (not identity data): a short description, subjects/genres, and the
    # work's history (owners, collections, exhibitions: {kind, label, start, end, wikidata_id}).
    description: str | None = None
    subjects: list[str] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    # Facets from Wikidata: what kind of object (P31), materials/technique (P186), movement/style
    # (P135), genre (P136), place of creation (P1071); and the Wikipedia summary when the work has
    # its own article ({text, url, license, license_url, attribution}).
    category: list[str] = field(default_factory=list)
    materials: list[str] = field(default_factory=list)
    movements: list[str] = field(default_factory=list)
    genres: list[str] = field(default_factory=list)
    created_in: str | None = None
    wikipedia: dict | None = None
    # Numbers in the artist's catalogues raisonnés, by the short code the collection file gives each
    # catalogue (Van Gogh: {"F": ["474"], "JH": ["1592"]}); the prefix ("F", "JH ") is stripped.
    catalogue_numbers: dict[str, list[str]] = field(default_factory=dict)
    status: Status = Status.NEEDS_REVIEW
    provenance: dict[str, dict] = field(default_factory=dict)

    def set(self, name: str, value, source: str) -> None:
        """Set a looked-up field and record where it came from."""
        if source not in SOURCES:
            raise ValueError(f"unknown source {source!r}")
        if name in {"status", "provenance", "id"}:
            raise ValueError(f"use set_status() for {name!r}")
        if self.status is Status.CONFIRMED:
            raise ConfirmationNotAllowed(f"{self.id} is confirmed; fields are frozen")
        if self.provenance.get(name, {}).get("source") == "human" and source != "human":
            return  # a person's value is never overwritten by the pipeline
        setattr(self, name, value)
        self.provenance[name] = {"source": source, "checked_at": now_iso()}

    def set_status(self, status: Status) -> None:
        """Pipeline status changes. Can never produce `confirmed`."""
        status = Status(status)
        if status is Status.CONFIRMED:
            raise ConfirmationNotAllowed("only a person can confirm (python -m raisonne.review)")
        if self.status is Status.CONFIRMED:
            return
        self.status = status

    def add_link(self, link: dict) -> bool:
        if any(l["url"] == link["url"] for l in self.links):
            return False
        self.links.append(link)
        return True

    def add_image(self, image: Image) -> bool:
        # a decision's drop_images (a file showing another work) stays dropped when a later step finds it again
        dropped = (self.suggestion or {}).get("drop_images")
        if dropped:
            from urllib.parse import unquote
            name = unquote((image.source_page or image.url).rsplit("/", 1)[-1].removeprefix("File:"))
            if name.replace("_", " ").lower() in {f.replace("_", " ").lower() for f in dropped}:
                return False
        for i in self.images:
            if i.url == image.url:   # known image: only fill a credit the source now states
                i.author = i.author or image.author
                i.credit = i.credit or image.credit
                return False
        self.images.append(image)
        return True

    # -- (de)serialisation --------------------------------------------------
    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Work":
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in d.items() if k in known}
        d["images"] = [Image(**i) for i in d.get("images", [])]
        d["status"] = Status(d.get("status", Status.NEEDS_REVIEW))
        return cls(**d)
