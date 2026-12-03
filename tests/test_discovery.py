import pytest

from raisonne import catalog
from raisonne.discover import commons_artist
from raisonne.discover.wikidata_artist import record_from_candidate
from raisonne.model import Image, Status, Work
from raisonne.review import choose_candidate, choose_no_match

CAND = {
    "wikidata_id": "Q1", "labels": {"es": "Granadina", "ca": "Granadina", "en": "Woman from Granada"},
    "years": [1914, 1915], "dims_cm": [[195.5, 125.5]], "collections": ["MNAC"],
    "inventory": [], "images": ["A b.jpg"], "commons_category": None,
}


def test_wikidata_record_fields_and_status():
    w = record_from_candidate("Hermen Anglada Camarasa", CAND)
    assert w.id == "wd-Q1"
    assert w.title_original == "Granadina"  # Catalan label preferred
    assert (w.year, w.dimensions_cm, w.lender) == ("1914/1915", "195.5 x 125.5", "MNAC")
    assert w.status is Status.AUTO_ACCEPTED
    assert w.collections == ["catalan-modernisme"]
    assert all(p["source"] == "wikidata" for p in w.provenance.values())


def test_merge_keeps_exhibition_values():
    bm = Work(id="bm-1", wikidata_id="Q1", collections=["barcelona-moderna"])
    bm.set("year", "um 1914", "csv")
    works = {"bm-1": bm}
    catalog.merge(works, record_from_candidate("Hermen Anglada Camarasa", CAND))
    assert list(works) == ["bm-1"]
    assert bm.year == "um 1914"  # printed by the exhibition, not replaced by Wikidata
    assert bm.title_original == "Granadina"  # missing field is filled
    assert "catalan-modernisme" in bm.collections


def test_consolidate_folds_commons_into_wikidata_record():
    wd = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    cm = Work(id="commons-9", wikidata_id="Q1", year="1914",
              images=[Image(url="https://x/a.jpg", kind="commons")],
              provenance={"year": {"source": "commons"}})
    works = {w.id: w for w in (wd, cm)}
    assert catalog.consolidate(works) == [("commons-9", "wd-Q1")]
    assert list(works) == ["wd-Q1"]
    assert wd.images[0].url == "https://x/a.jpg"
    assert wd.year == "1914" and wd.merged_from == ["commons-9"]


def test_consolidate_never_removes_confirmed():
    a = Work(id="commons-1", wikidata_id="Q1", status=Status.CONFIRMED)
    b = Work(id="wd-Q1", wikidata_id="Q1")
    works = {w.id: w for w in (a, b)}
    catalog.consolidate(works)
    assert "commons-1" in works  # the confirmed one is kept (and ranked first)


# -- commons walk ------------------------------------------------------------------
def _file(pageid, title, w=4000, h=3000, obj=None, date=None):
    meta = {"LicenseShortName": {"value": "CC BY-SA 4.0"}}
    if obj:
        meta["ObjectName"] = {"value": obj}
    if date:
        meta["DateTimeOriginal"] = {"value": date}
    return {"pageid": pageid, "ns": 6, "title": title, "imageinfo": [{
        "url": f"https://upload.test/{pageid}.jpg?utm_source=x", "descriptionurl": f"https://c.test/{pageid}",
        "width": w, "height": h, "mime": "image/jpeg", "extmetadata": meta}]}


TREE = {
    "Category:Works by X": [
        _file(1, "File:Known.jpg"),
        _file(2, "File:Loose.jpg", obj='Cala Encantada title QS:P1476,en:"Cala Encantada (Majorca)"', date="1901"),
        {"pageid": 10, "ns": 14, "title": "Category:Terraced Village by X"},
        {"pageid": 11, "ns": 14, "title": "Category:Works by X in the Museum"},
    ],
    "Category:Terraced Village by X": [_file(3, "File:TV1.jpg"), _file(4, "File:TV2.jpg", w=6500)],
    "Category:Works by X in the Museum": [{"pageid": 12, "ns": 14, "title": "Category:Orchard by X"}],
    "Category:Orchard by X": [_file(5, "File:Orchard.jpg")],
}


class FakeHttp:
    def get_json(self, url, params=None, check_robots=False):
        pages = TREE[params["gcmtitle"]]
        return {"query": {"pages": {str(p["pageid"]): p for p in pages}}}


def test_commons_discover_groups_work_categories_and_skips_known():
    cands = [{**CAND, "images": ["Known.jpg"]}]
    recs = {w.id: w for w in commons_artist.discover(FakeHttp(), "X", "Works by X", cands, "test-collection")}
    assert set(recs) == {"commons-cat-terraced-village-by-x", "commons-cat-orchard-by-x", "commons-2"}
    tv = recs["commons-cat-terraced-village-by-x"]
    assert tv.title_original == "Terraced Village" and len(tv.images) == 2
    loose = recs["commons-2"]
    assert loose.title_original == "Cala Encantada (Majorca)"
    assert loose.year == "1901"
    assert "?" not in loose.images[0].url
    assert all(w.status is Status.NEEDS_REVIEW for w in recs.values())


# -- review helpers ----------------------------------------------------------------
def test_choose_candidate_sets_human_match():
    w = Work(id="bm-1", match_candidates=[{"wikidata_id": "Q7"}, {"wikidata_id": "Q8"}])
    choose_candidate(w, 2)
    assert w.wikidata_id == "Q8" and w.provenance["wikidata_id"]["source"] == "human"
    assert w.status is Status.NEEDS_REVIEW  # choosing is not confirming
    with pytest.raises(ValueError):
        choose_candidate(w, 3)


def test_choose_no_match_is_protected_from_pipeline():
    w = Work(id="bm-6")
    choose_no_match(w)
    w.set("wikidata_id", "Q99", "wikidata")
    assert w.wikidata_id is None


# -- links -------------------------------------------------------------------------
def test_parse_links_from_wikidata():
    from raisonne.links import parse_links
    E = "http://www.wikidata.org/entity/"
    resp = {"results": {"bindings": [
        {"item": {"value": E + "Q1"}, "prop": {"value": E + "P973"},
         "val": {"value": "https://www.museunacional.cat/en/colleccio/terraced-village/"}},
        {"item": {"value": E + "Q1"}, "prop": {"value": E + "P4701"}, "val": {"value": "6gHNF5zatOaejQ"}},
        {"item": {"value": E + "Q1"}, "prop": {"value": E + "P4701"}, "val": {"value": "6gHNF5zatOaejQ"}},
    ]}}
    links = parse_links(resp)["Q1"]
    assert [l["kind"] for l in links] == ["lender_page", "google_arts_culture"]
    assert links[1]["url"] == "https://artsandculture.google.com/asset/wd/6gHNF5zatOaejQ"


def test_links_survive_consolidation():
    keep = Work(id="wd-Q1", wikidata_id="Q1")
    other = Work(id="commons-2", wikidata_id="Q1", links=[{"url": "https://m/1", "kind": "lender_page"}])
    works = {w.id: w for w in (keep, other)}
    catalog.consolidate(works)
    assert works["wd-Q1"].links[0]["url"] == "https://m/1"


def test_file_name_is_never_a_title():
    page = _file(7, "File:MIR2.jpg")
    page["imageinfo"][0]["extmetadata"]["ImageDescription"] = {"value": "Detall <b>Murals</b> de la Casa Trinxet"}
    w = commons_artist._record("X", "commons-7", None, page, "test-collection")
    assert w.title_original is None and "title_original" not in w.provenance
    assert w.notes == ["Commons file 'MIR2.jpg': Detall Murals de la Casa Trinxet"]


def test_display_title_falls_back_to_marked_file_name():
    from raisonne.review_server import display_title
    w = Work(id="commons-7", notes=["Commons file 'MIR2.jpg': Detall Murals"])
    assert display_title(w) == "[no title] MIR2.jpg"


def test_object_name_equal_to_file_name_is_not_a_title():
    # Commons fills ObjectName with the file name when the page states no title.
    page = _file(8, "File:MIR_5.jpg", obj="MIR 5")
    assert commons_artist.object_name(page) is None
    page = _file(9, "File:Cala.jpg", obj="Cala Encantada (Majorca)")
    assert commons_artist.object_name(page) == "Cala Encantada (Majorca)"


def test_weaker_source_never_overwrites_stronger():
    wd = record_from_candidate("Joaquim Mir", {**CAND, "labels": {"ca": "Aigües de Moguda"}})
    works = {wd.id: wd}
    cm = Work(id="commons-5", wikidata_id="Q1", status=Status.NEEDS_REVIEW)
    cm.set("title_original", "Aguas de Moguda (Mir)", "commons")
    catalog.merge(works, cm)
    assert wd.title_original == "Aigües de Moguda"
    assert wd.status is Status.AUTO_ACCEPTED  # another source's record does not move status
    eu = Work(id="eu-1", wikidata_id="Q1")
    eu.set("year", "c. 1914", "europeana")
    catalog.merge(works, eu)
    assert wd.year == "1914/1915"
    better = record_from_candidate("Joaquim Mir", {**CAND, "labels": {"ca": "Aigües de Moguda (1917)"}})
    catalog.merge(works, better)  # same source may update
    assert wd.title_original == "Aigües de Moguda (1917)"


def test_rediscovery_keeps_review_status_from_findings():
    wd = record_from_candidate("Joaquim Mir", CAND)
    wd.set_status(Status.NEEDS_REVIEW)  # e.g. demoted by a web finding
    works = {wd.id: wd}
    other = Work(id="commons-9", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    catalog.merge(works, other)
    assert wd.status is Status.NEEDS_REVIEW


def test_merge_never_promotes_status():
    wd = record_from_candidate("Joaquim Mir", CAND)
    wd.set_status(Status.NEEDS_REVIEW)
    works = {wd.id: wd}
    catalog.merge(works, record_from_candidate("Joaquim Mir", CAND))  # same id, auto_accepted
    assert wd.status is Status.NEEDS_REVIEW


def test_duplicate_notes_for_shared_inventory():
    from raisonne.discover.wikidata_artist import duplicate_notes
    a = {**CAND, "wikidata_id": "Q1", "inventory": ["010886-000"], "collections": ["MNAC"], "images": ["x.jpg"]}
    b = {**CAND, "wikidata_id": "Q2", "inventory": ["010886-000"], "collections": ["MNAC"], "images": []}
    c = {**CAND, "wikidata_id": "Q3", "inventory": ["010886-000"], "collections": ["Other museum"], "images": []}
    notes = duplicate_notes([a, b, c])
    assert set(notes) == {"Q1", "Q2"}
    assert "Q1 (has an image)" in notes["Q2"] and "Q2 (no image)" in notes["Q1"]


# -- one record per object ----------------------------------------------------------
def _dup(qid, dims=None, years=(1903,), images=()):
    return {**CAND, "wikidata_id": qid, "inventory": ["010891-000"], "collections": ["MNAC"],
            "dims_cm": [list(dims)] if dims else [], "years": list(years), "images": list(images)}


def test_duplicate_groups_missing_values_are_no_conflict_but_different_sizes_are():
    from raisonne.discover.wikidata_artist import duplicate_groups
    g = duplicate_groups([_dup("Q1", dims=(102, 128)), _dup("Q2")])
    assert g[0]["qids"] == ["Q1", "Q2"] and not g[0]["conflict"]
    g = duplicate_groups([_dup("Q1", dims=(121, 64)), _dup("Q2", dims=(121, 164))])
    assert g[0]["conflict"]
    g = duplicate_groups([_dup("Q1", years=(1903,)), _dup("Q2", years=(1920,))])
    assert g[0]["conflict"]


def test_fold_duplicate_items_keeps_richest_and_rediscovery_does_not_flip_qid():
    from raisonne.discover.wikidata_artist import duplicate_groups
    rich = record_from_candidate("Joaquim Mir", _dup("Q2", dims=(102, 128), images=["a.jpg"]))
    rich.add_image(Image(url="https://x/a.jpg", kind="commons"))
    poor = record_from_candidate("Joaquim Mir", _dup("Q1"))
    works = {w.id: w for w in (rich, poor)}
    groups = duplicate_groups([_dup("Q1"), _dup("Q2", dims=(102, 128))])
    assert catalog.fold_duplicate_items(works, groups) == [("wd-Q1", "wd-Q2")]
    assert list(works) == ["wd-Q2"] and rich.merged_from == ["wd-Q1"]
    assert any("Merged duplicate Wikidata item Q1" in n for n in rich.notes)
    catalog.merge(works, record_from_candidate("Joaquim Mir", _dup("Q1")))  # next discover run
    assert list(works) == ["wd-Q2"] and rich.wikidata_id == "Q2"


def test_conflicting_duplicates_and_confirmed_records_are_not_folded():
    a = Work(id="wd-Q1", wikidata_id="Q1", status=Status.CONFIRMED)
    b = Work(id="wd-Q2", wikidata_id="Q2", images=[Image(url="u", kind="commons")])
    works = {w.id: w for w in (a, b)}
    assert catalog.fold_duplicate_items(works, [{"qids": ["Q1", "Q2"], "conflict": True,
                                                 "inventory": "1", "collection": "M"}]) == []
    catalog.fold_duplicate_items(works, [{"qids": ["Q1", "Q2"], "conflict": False, "inventory": "1", "collection": "M"}])
    assert "wd-Q1" in works  # confirmed one kept


def test_fold_same_file_only_with_exactly_one_target():
    img = Image(url="https://x/same.jpg", kind="commons")
    wd = Work(id="wd-Q1", wikidata_id="Q1", images=[img], status=Status.AUTO_ACCEPTED)
    cm = Work(id="commons-5", images=[img])
    works = {w.id: w for w in (wd, cm)}
    assert catalog.fold_same_file(works) == [("commons-5", "wd-Q1")]
    wd2 = Work(id="wd-Q2", wikidata_id="Q2", images=[img])
    cm2 = Work(id="commons-6", images=[img])
    works = {w.id: w for w in (wd, wd2, cm2)}
    assert catalog.fold_same_file(works) == []  # ambiguous: two records use the file


def test_duplicate_fold_keeps_the_wikidata_record_not_a_matched_photo():
    from raisonne.discover.wikidata_artist import duplicate_groups
    wd_a = record_from_candidate("Joaquim Mir", _dup("Q2", dims=(102, 128)))
    photo = Work(id="commons-7", wikidata_id="Q2", status=Status.AUTO_ACCEPTED,
                 images=[Image(url=f"https://x/{i}.jpg", kind="commons") for i in range(3)])
    wd_b = record_from_candidate("Joaquim Mir", _dup("Q1"))
    works = {w.id: w for w in (wd_a, photo, wd_b)}
    catalog.fold_duplicate_items(works, duplicate_groups([_dup("Q1"), _dup("Q2", dims=(102, 128))]))
    assert list(works) == ["wd-Q2"] and len(works["wd-Q2"].images) == 3


@pytest.mark.parametrize("name,grouping", [
    ("Paintings by Joaquim Mir in the Museu Nacional d'Art de Catalunya", True),
    ("Self portraits by Ramon Casas", True),
    ("Paintings of Paris by Santiago Rusiñol", True),
    ("Paintings by Santiago Rusiñol by year", True),
    ("Shadow puppets by Ramon Casas and Josep Meifrèn for Els Quatre Gats", True),
    ("Portrait of Miquel Utrillo by Santiago Rusiñol - Museu Nacional d'Art de Catalunya", False),
    ("Estudi (Study) by Ramon Casas - MNAC 004035-000", False),
    ("La Carrega", False),
    ("Terraced Village by Joaquim Mir", False),
])
def test_grouping_categories(name, grouping):
    from raisonne.discover.commons_artist import GROUPING
    assert bool(GROUPING.match(name)) is grouping


def test_writings_are_skipped():
    from raisonne.discover.commons_artist import SKIP
    assert SKIP.match("Books by Santiago Rusiñol") and SKIP.match("Theater plays by Santiago Rusiñol")
    assert not SKIP.match("Drawings by Santiago Rusiñol")
