"""Collections: the movements, exhibitions or museums the catalog covers (SPEC: Technical architecture).

Each collection is a TOML file in collections/ (id, kind, name, title, description, sources, artists,
optional seed_csv). Its own data (findings, source documents) lives in collections/<id>/.
Adding a movement or a museum means adding a file, not code.
"""
from __future__ import annotations

import functools
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COLLECTIONS_DIR = ROOT / "collections"
KINDS = {"movement", "exhibition", "museum"}
DEFAULT_TITLE_LANGS = ("ca", "es", "en", "de", "fr")


@dataclass
class Collection:
    id: str
    kind: str
    name: str
    title: str = ""
    description: str = ""
    url: str | None = None
    sources: list[str] = field(default_factory=list)
    artists: list[dict] = field(default_factory=list)
    seed_csv: str | None = None
    # Which Wikidata label is the display title, in order of preference (owner, 2026-11-30); all other
    # labels and aliases are kept as alternative titles for search.
    title_langs: list[str] = field(default_factory=lambda: list(DEFAULT_TITLE_LANGS))

    @property
    def dir(self) -> Path:
        return COLLECTIONS_DIR / self.id

    @property
    def findings_dir(self) -> Path:
        return self.dir / "findings"


def load_collections(directory: Path = COLLECTIONS_DIR) -> list[Collection]:
    out = []
    for path in sorted(Path(directory).glob("*.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        c = Collection(**{k: v for k, v in data.items() if k in Collection.__dataclass_fields__})
        if c.id != path.stem:
            raise ValueError(f"{path.name}: id {c.id!r} must match the file name")
        if c.kind not in KINDS:
            raise ValueError(f"{path.name}: kind must be one of {sorted(KINDS)}")
        for a in c.artists:
            if not a.get("name") or not a.get("wikidata_id"):
                raise ValueError(f"{path.name}: every artist needs name and wikidata_id")
        out.append(c)
    return out


def get(collection_id: str, directory: Path = COLLECTIONS_DIR) -> Collection:
    for c in load_collections(directory):
        if c.id == collection_id:
            return c
    raise KeyError(collection_id)


def artists(directory: Path = COLLECTIONS_DIR) -> dict[str, dict]:
    """Every artist across collections: name -> {wikidata_id, commons_category, collections, discover, home}.
    `home` is the first collection that discovers the artist's works (new records join it)."""
    out: dict[str, dict] = {}
    for c in load_collections(directory):
        for a in c.artists:
            info = out.setdefault(a["name"], {"name": a["name"], "wikidata_id": a["wikidata_id"],
                                              "commons_category": None, "collections": [], "discover": False,
                                              "home": None})
            if info["wikidata_id"] != a["wikidata_id"]:
                raise ValueError(f"{a['name']}: different Wikidata IDs in different collections")
            info["collections"].append(c.id)
            info["commons_category"] = info["commons_category"] or a.get("commons_category")
            info["catalogues"] = info.get("catalogues") or a.get("catalogues", [])
            info["wikipedia_lists"] = info.get("wikipedia_lists") or a.get("wikipedia_lists", [])
            info["museum_sources"] = info.get("museum_sources") or a.get("museum_sources", [])
            if a.get("discover"):
                info["discover"] = True
                info["home"] = info["home"] or c.id
    kinds = {c.id: c.kind for c in load_collections(directory)}
    for info in out.values():
        movement = next((c for c in info["collections"] if kinds[c] == "movement"), None)
        info["home"] = info["home"] or movement or info["collections"][0]
    return out


@functools.lru_cache(maxsize=1)
def _default_artists() -> dict[str, dict]:
    return artists()


def home(artist: str) -> str:
    """The collection new records of this artist join."""
    return _default_artists()[artist]["home"]


def findings_paths(directory: Path = COLLECTIONS_DIR) -> list[Path]:
    return sorted(Path(directory).glob("*/findings/*.json"))


def title_langs(collection_id: str | None) -> list[str]:
    """The display-title languages of a collection (default: Catalan first, as for Catalan Modernisme)."""
    try:
        return get(collection_id).title_langs if collection_id else list(DEFAULT_TITLE_LANGS)
    except KeyError:
        return list(DEFAULT_TITLE_LANGS)
