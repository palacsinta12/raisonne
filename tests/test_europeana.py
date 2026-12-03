import json
from pathlib import Path

import pytest

from raisonne import catalog
from raisonne.discover import europeana
from raisonne.http import Http
from raisonne.match import match_work, parse_years
from raisonne.model import Status, Work

FIX = json.loads((Path(__file__).parent / "fixtures" / "europeana_H703420.json").read_text(encoding="utf-8"))


class FakeHttp:
    def get_json(self, url, params=None, check_robots=False):
        assert url == europeana.RECORD.format(FIX["item"]["id"])
        return FIX["record"]


def test_record_from_real_europeana_item():
    w = europeana.record_from_item(FakeHttp(), "Joaquim Mir", FIX["item"])
    assert w.id.startswith("eu-") and w.status is Status.NEEDS_REVIEW
    assert (w.year, w.dimensions_cm, w.medium) == ("c. 1903", "102 x 128", "Oil on canvas")
    assert w.lender == "National Museum of Art of Catalonia"
    img = w.images[0]
    assert (img.width_px, img.height_px) == (3000, 2405)  # size from the record's webResources
    assert img.license_text == "http://creativecommons.org/licenses/by-nc/4.0/"  # verbatim rights URI
    assert img.iiif_manifest.startswith("https://iiif.europeana.eu/")
    assert w.links[0]["url"].startswith("https://www.museunacional.cat/")
    assert all(p["source"] == "europeana" for p in w.provenance.values())


def test_duplicate_wikidata_items_block_auto_accept():
    # Wikidata holds two items for El roc de l'estany with identical data: must go to review.
    w = europeana.record_from_item(FakeHttp(), "Joaquim Mir", FIX["item"])
    dup = {"labels": {"ca": "El roc de l'estany"}, "years": [1903], "dims_cm": [[102.0, 128.0]],
           "collections": ["Museu Nacional d'Art de Catalunya"], "images": []}
    match_work(w, [{**dup, "wikidata_id": "Q1"}, {**dup, "wikidata_id": "Q2"}])
    assert w.status is Status.NEEDS_REVIEW and w.wikidata_id is None
    match_work(w, [{**dup, "wikidata_id": "Q1"}])
    assert w.status is Status.AUTO_ACCEPTED and w.wikidata_id == "Q1"


@pytest.mark.parametrize("text,expected", [
    ("c. 1903", (1902, 1904)), ("c.1903", (1902, 1904)), ("ca. 1910", (1909, 1911)),
    ("hacia 1900", (1899, 1901)), ("c. 1906-1909", (1905, 1910)), ("1903", (1903, 1903)),
])
def test_circa_forms(text, expected):
    assert parse_years(text) == expected


def test_rediscovery_of_merged_record_does_not_duplicate():
    wd = Work(id="wd-Q1", wikidata_id="Q1", merged_from=["eu-x"])
    works = {"wd-Q1": wd}
    catalog.merge(works, Work(id="eu-x", year="c. 1903", provenance={"year": {"source": "europeana"}}))
    assert list(works) == ["wd-Q1"]


def test_api_key_redacted_from_cache(tmp_path):
    class S:
        headers = {}
        def get(self, url, params=None, timeout=None):
            class R:
                status_code, text = 200, '{"apikey": "SECRET123", "items": []}'
                def raise_for_status(self): pass
            return R()
    h = Http(cache_dir=tmp_path, session=S(), sleep=lambda _: None)
    h.add_secret("SECRET123")
    assert "SECRET123" not in h.get_text("https://api.test/search")
    assert not any("SECRET123" in f.read_text() for f in tmp_path.rglob("*.json"))


def test_search_accepts_wikidata_aliases_but_not_looser_names(monkeypatch):
    from raisonne.discover import europeana as eu

    class H:
        def get_json(self, url, params):
            return {"totalResults": 3, "items": [
                {"type": "IMAGE", "dcCreator": ["Francesc Xavier Gosé"]},
                {"type": "IMAGE", "dcCreator": ["Gosé"]},
                {"type": "IMAGE", "dcCreator": ["Alabern Gosé, Xavier"]}]}
    got = eu.search(H(), "Xavier Gosé", ["Francesc Xavier Gosé", "Gosé"])
    assert [i["dcCreator"] for i in got] == [["Francesc Xavier Gosé"]]
