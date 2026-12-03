import json
from pathlib import Path

import pytest

from raisonne import catalog
from raisonne.discover.seed_csv import load_seed
from raisonne.images import commons
from raisonne.images.tiers import best, tier
from raisonne.match import match_work, parse_dims, parse_years
from raisonne.model import Image, Status, Work
from raisonne.wikidata import parse_works

FIX = Path(__file__).parent / "fixtures"
CANDS = json.loads((FIX / "wikidata_candidates.json").read_text(encoding="utf-8"))


@pytest.fixture
def seeds():
    return {w.id: w for w in load_seed()}


def run_match(w):
    match_work(w, CANDS[w.artist])
    return w


# -- parsing --------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("1907", (1907, 1907)), ("1901/02", (1901, 1902)), ("um 1914", (1913, 1915)),
    ("1897-1898", (1897, 1898)), (None, None), ("undatiert", None),
])
def test_parse_years(text, expected):
    assert parse_years(text) == expected


def test_parse_dims():
    assert parse_dims("195.5 x 125.5") == (195.5, 125.5)
    assert parse_dims("144 x 140,3") == (144.0, 140.3)


def test_parse_works_converts_mm_and_dedupes_rows():
    cm, mm = "http://www.wikidata.org/entity/Q174728", "http://www.wikidata.org/entity/Q174789"

    def row(year, h, hu, label="x"):
        return {
            "item": {"value": "http://www.wikidata.org/entity/Q1"},
            "label": {"value": label, "xml:lang": "ca"},
            "inception": {"value": f"{year}-01-01T00:00:00Z"},
            "hAmt": {"value": h}, "hUnit": {"value": hu},
            "wAmt": {"value": "1255"}, "wUnit": {"value": mm},
            "image": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/A%20b.jpg"},
        }

    works = parse_works({"results": {"bindings": [row(1915, "1955", mm), row(1914, "1955", mm)]}})
    assert len(works) == 1
    w = works[0]
    assert w["years"] == [1914, 1915]
    assert w["dims_cm"] == [[195.5, 125.5]]
    assert w["images"] == ["A b.jpg"]


# -- matching against real Wikidata candidates ------------------------------------
def test_exact_title_with_year_is_auto_accepted(seeds):
    w = run_match(seeds["bm-5"])  # Casas, Tandem (de label exact, year agrees)
    assert w.status is Status.AUTO_ACCEPTED
    assert w.wikidata_id == "Q4889277"
    assert w.provenance["wikidata_id"]["source"] == "wikidata"


def test_same_title_other_versions_not_confused(seeds):
    # Casas painted several "Moulin de la Galette" works; only the Liceo one is exact + agrees.
    w = run_match(seeds["bm-4"])
    assert w.wikidata_id == "Q24276148"


def test_translated_title_auto_accepted_when_lender_size_and_year_agree(seeds):
    # German exhibition titles never equal the Catalan/Spanish labels; the object data decides.
    expected = {"bm-1": "Q21789797", "bm-2": "Q22329824", "bm-3": "Q27667842"}
    for wid, qid in expected.items():
        w = run_match(seeds[wid])
        assert w.status is Status.AUTO_ACCEPTED
        assert w.wikidata_id == qid


def test_object_match_needs_all_three_lender_size_year(seeds):
    w = seeds["bm-1"]
    w.dimensions_cm = None  # lender + year alone are not enough without a title match
    run_match(w)
    assert w.status is Status.NEEDS_REVIEW and w.wikidata_id is None


def test_two_strong_candidates_go_to_review():
    # e.g. duplicate Wikidata items for the same painting
    cand = {"labels": {"ca": "Paisatge"}, "years": [1903], "dims_cm": [[60.0, 80.0]],
            "collections": ["Museu Abelló"], "images": []}
    w = Work(id="x", title_de="Landschaft", year="1903", dimensions_cm="60 x 80", lender="Museu Abelló")
    match_work(w, [{**cand, "wikidata_id": "Q1"}, {**cand, "wikidata_id": "Q2"}])
    assert w.status is Status.NEEDS_REVIEW and w.wikidata_id is None


def test_different_fragment_same_commission_not_accepted(seeds):
    # Mir's Casa Trinxet decoration: Wikidata has a fragment in the Museu Abello, not ours.
    w = run_match(seeds["bm-6"])
    assert w.status is Status.NEEDS_REVIEW
    assert w.wikidata_id is None


def test_matching_never_confirms(seeds):
    for w in seeds.values():
        run_match(w)
        assert w.status is not Status.CONFIRMED


def test_rerun_keeps_confirmed(seeds, tmp_path):
    w = seeds["bm-1"]
    w.status = Status.CONFIRMED  # as if the owner confirmed via review.py
    w.wikidata_id = "Q21789797"
    run_match(w)
    assert w.status is Status.CONFIRMED and w.wikidata_id == "Q21789797"


def test_seed_never_writes_csv(tmp_path):
    before = catalog.WORKS_CSV.read_bytes()
    works = {}
    for w in load_seed():
        catalog.merge(works, w)
    catalog.save(works, tmp_path / "catalog.json")
    assert catalog.WORKS_CSV.read_bytes() == before
    assert all(w.provenance["title_de"]["source"] == "csv" for w in works.values())


# -- commons --------------------------------------------------------------------
def test_commons_license_verbatim_and_tracking_stripped():
    resp = json.loads((FIX / "commons_imageinfo.json").read_text(encoding="utf-8"))
    imgs = commons._parse(resp, "wikidata P18")
    assert len(imgs) == 1  # the PDF is skipped
    img = imgs[0]
    assert img.license_text == "CC BY-SA 4.0 <i>(exact text)</i>"
    assert "?" not in img.url and "?" not in img.source_page
    assert (img.width_px, img.height_px, img.via) == (6109, 5316, "wikidata P18")


# -- tiers ----------------------------------------------------------------------
@pytest.mark.parametrize("edge,expected", [
    (2999, "basic"), (3000, "good"), (5999, "good"), (6000, "excellent"),
])
def test_tier_boundaries(edge, expected):
    assert tier(Image(url="u", kind="commons", width_px=edge, height_px=100)) == expected


def test_best_picks_longest_edge():
    a = Image(url="a", kind="commons", width_px=600, height_px=613)
    b = Image(url="b", kind="commons", width_px=4000, height_px=3000)
    assert best([a, b]) is b
    assert best([]) is None


def test_size_conflict_cancels_title_match():
    # a study (48 x 62 cm) shares its title with the large painting (209 x 253 cm)
    painting = {"wikidata_id": "Q1", "labels": {"en": "The Beggars Cathedral"}, "years": [1898],
                "dims_cm": [[209.3, 253.0]], "collections": ["MNAC"], "images": []}
    study = {"wikidata_id": "Q2", "labels": {"ca": "La catedral dels pobres (dibuix)"}, "years": [1898],
             "dims_cm": [[48.3, 62.5]], "collections": ["MNAC"], "images": []}
    w = Work(id="eu-1", title_original="The Beggars Cathedral", year="c. 1898", dimensions_cm="48.3 x 62.5",
             lender="MNAC")
    match_work(w, [painting, study])
    assert w.status is Status.AUTO_ACCEPTED and w.wikidata_id == "Q2"


def test_merge_keeps_a_more_precise_year_from_the_same_source():
    from raisonne import catalog
    from raisonne.model import Status, Work
    old = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    old.set("year", "1890s", "wikidata")
    works = {"wd-Q1": old}
    new = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    new.set("year", "1890", "wikidata")
    catalog.merge(works, new)
    assert old.year == "1890s"
    newer = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    newer.set("year", "1905", "wikidata")          # a different date is a real change
    catalog.merge(works, newer)
    assert old.year == "1905"


def test_merge_ignores_reordered_lenders_and_folded_duplicates():
    from raisonne import catalog
    from raisonne.model import Status, Work
    old = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED, merged_from=["wd-Q2"])
    old.set("lender", "Museu A; Museum A", "wikidata")
    old.set("title_original", "Corridor", "wikidata")
    works = {"wd-Q1": old}
    same = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    same.set("lender", "Museum A; Museu A", "wikidata")
    catalog.merge(works, same)
    assert old.lender == "Museu A; Museum A"
    dup = Work(id="wd-Q2", wikidata_id="Q2", status=Status.AUTO_ACCEPTED)
    dup.set("title_original", "Corredor", "wikidata")
    assert catalog.find(works, dup) is old        # found through merged_from
    catalog.merge(works, dup)
    assert old.title_original == "Corridor"


def test_strip_catalogue_code():
    from raisonne.wikidata import strip_code
    assert strip_code("F", "F474a") == "474a"
    assert strip_code("JH", "JH Add. 21") == "Add. 21"
    assert strip_code("F", "474") == "474" and strip_code("F", "F 9") == "9"


def test_coverage_counts_missing_and_numbers_claimed_twice():
    from raisonne import coverage
    from raisonne.model import Work
    ws = [Work(id="a", artist="V", catalogue_numbers={"JH": ["1"], "F": ["10"]}),
          Work(id="b", artist="V", catalogue_numbers={"JH": ["3", "Add. 2"], "F": ["10"]}),
          Work(id="c", artist="V"), Work(id="d", artist="V", catalogue_numbers={"JH": ["2"]}, excluded="dup")]
    cov = coverage.build({w.id: w for w in ws}, {"V": {"catalogues": [{"code": "JH", "size": 5}, {"code": "F"}]}})
    jh, f = cov["V"]["catalogues"]["JH"], cov["V"]["catalogues"]["F"]
    assert jh["covered"] == 2 and jh["missing"] == ["2", "4-5"] and jh["held"] == 3
    assert f["claimed_twice"] == {"10": ["a", "b"]} and "size" not in f
    assert cov["V"]["records_without_number"] == ["c"]


def test_merge_takes_catalogue_numbers():
    from raisonne import catalog
    from raisonne.model import Work
    old = Work(id="wd-Q1", wikidata_id="Q1")
    new = Work(id="wd-Q1", wikidata_id="Q1")
    new.set("catalogue_numbers", {"JH": ["7"]}, "wikidata")
    works = {"wd-Q1": old}
    catalog.merge(works, new)
    assert works["wd-Q1"].catalogue_numbers == {"JH": ["7"]}



def test_records_with_different_catalogue_numbers_never_match():
    from raisonne.match import catalogue_numbers_agree
    a = Work(id="vgm-d0058", catalogue_numbers={"JH": ["371"], "F": ["933"]})
    assert not catalogue_numbers_agree(a, Work(id="wd-Q1", catalogue_numbers={"JH": ["489"]}))
    assert catalogue_numbers_agree(a, Work(id="wd-Q2", catalogue_numbers={"JH": ["371"]}))
    assert catalogue_numbers_agree(a, Work(id="wd-Q3"))          # an item without numbers may still match
    assert catalogue_numbers_agree(a, None)


def test_consolidate_never_folds_records_with_different_numbers_into_one_item():
    from raisonne import catalog
    from raisonne.model import Status, Work
    series = Work(id="wd-Q5074352", artist="Claude Monet", wikidata_id="Q5074352", status=Status.AUTO_ACCEPTED)
    a = Work(id="wplist-a", artist="Claude Monet", wikidata_id="Q5074352", catalogue_numbers={"W": ["1528"]})
    b = Work(id="wplist-b", artist="Claude Monet", wikidata_id="Q5074352", catalogue_numbers={"W": ["1542"]})
    same = Work(id="commons-1", artist="Claude Monet", wikidata_id="Q9", catalogue_numbers={"W": ["7"]})
    item = Work(id="wd-Q9", artist="Claude Monet", wikidata_id="Q9", catalogue_numbers={"W": ["7"]}, status=Status.AUTO_ACCEPTED)
    works = {w.id: w for w in [series, a, b, same, item]}
    assert catalog.consolidate(works) == [("commons-1", "wd-Q9")]
    assert "wplist-a" in works and works["wplist-a"].wikidata_id is None and works["wplist-a"].status is Status.NEEDS_REVIEW
    assert works["wd-Q5074352"].catalogue_numbers == {}


def test_letter_suffix_with_a_space_and_dropping_an_image_that_shows_another_work():
    from raisonne import suggestions
    from raisonne.model import Image, Work
    from raisonne.wikidata import strip_code
    assert strip_code("W", "827 a") == "827a"
    # Degas: Schulman "MS-821"; Lemoisne "I-142" (volume I, number 142) and "877."
    assert strip_code("MS", "MS-821") == "821"
    assert strip_code("L", "I-142") == "142" and strip_code("L", "877.") == "877" and strip_code("L", "478b") == "478b"
    w = Work(id="wplist-x", images=[Image(url="https://upload.wikimedia.org/a/Claude_Monet%2C_Le_Grand_Canal.jpg", kind="commons")])
    suggestions.apply(w, {"kind": "keep", "drop_images": ["Claude Monet, Le Grand Canal.jpg"]}, "llm")
    assert w.images == [] and w.notes and w.status.value == "auto_accepted"
    # a later step (images, from a Commons category) finding the dropped file again does not bring it back
    w.suggestion = {"kind": "keep", "applied": "auto", "drop_images": ["Claude Monet, Le Grand Canal.jpg"]}
    assert not w.add_image(Image(url="https://upload.wikimedia.org/b/Claude_Monet,_Le_Grand_Canal.jpg", kind="commons",
                                 source_page="https://commons.wikimedia.org/wiki/File:Claude_Monet,_Le_Grand_Canal.jpg"))
    assert w.add_image(Image(url="https://upload.wikimedia.org/c/Other.jpg", kind="commons")) and len(w.images) == 1


def test_non_catalogue_statements_are_not_numbers(monkeypatch):
    from raisonne import wikidata
    rows = [{"item": {"value": "http://www.wikidata.org/entity/Q1"}, "num": {"value": "Non-D"}, "cat": {"value": "http://www.wikidata.org/entity/QD"}},
            {"item": {"value": "http://www.wikidata.org/entity/Q2"}, "num": {"value": "D 12"}, "cat": {"value": "http://www.wikidata.org/entity/QD"}}]

    class FakeHttp:
        def get_json(self, url, params):
            return {"results": {"bindings": rows}}
    assert wikidata.catalogue_numbers(FakeHttp(), "Q175130", [{"code": "D", "wikidata_id": "QD"}]) == {"Q2": {"D": ["12"]}}


def test_catalogue_links_from_url_template():
    from raisonne.links import catalogue_links
    from raisonne.model import Work
    w = Work(id="wd-Q1", artist="Edgar Degas")
    w.set("catalogue_numbers", {"MS": ["4"], "L": ["106"]}, "wikidata")
    artists = {"Edgar Degas": {"catalogues": [{"code": "L"}, {"code": "MS", "url": "https://example.org/artworks/{}"}]}}
    assert catalogue_links([w], artists) == 1
    assert w.links == [{"url": "https://example.org/artworks/4", "kind": "catalogue_page", "source": "wikidata",
                        "via": "catalogue MS 4"}]
    assert catalogue_links([w], artists) == 0   # not added twice
