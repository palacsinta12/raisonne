import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_package_imports():
    import raisonne  # noqa: F401


def test_seed_csv_has_seven_works():
    with open(ROOT / "data" / "works.csv", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 7
    assert [r["id"] for r in rows] == [str(i) for i in range(1, 8)]
    expected = {"id", "artist", "title_de", "year", "medium", "dimensions_cm", "lender"}
    assert set(rows[0].keys()) == expected
