"""Read data/works.csv (never written) into exhibition records."""
from __future__ import annotations

import csv
from pathlib import Path

from ..catalog import WORKS_CSV
from ..model import Work

FIELDS = ("artist", "title_de", "year", "medium", "dimensions_cm", "lender")


def load_seed(path: Path = WORKS_CSV, collection: str = "barcelona-moderna") -> list[Work]:
    """Records of an exhibition collection's seed CSV (collections/<id>.toml: seed_csv)."""
    works = []
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            w = Work(id=f"bm-{row['id']}", collections=[collection])
            for name in FIELDS:
                w.set(name, row[name] or None, "csv")
            w.set("exhibited_in", collection, "csv")
            works.append(w)
    return works
