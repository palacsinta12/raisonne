from raisonne import findings
from raisonne.model import Image, Status, Work

URL = "https://example.test/page"


def test_new_record_and_idempotent():
    works = {}
    f = [{"new": {"id": "web-x", "artist": "Ramon Casas", "title_original": "T", "year": "1892",
                  "collections": ["barcelona-moderna"], "exhibited_in": "barcelona-moderna"},
          "source_url": URL, "notes": ["lent to the show"]}]
    assert findings.apply(works, f) == ["new web-x"]
    findings.apply(works, f)
    w = works["web-x"]
    assert len(works) == 1 and len(w.notes) == 1
    assert w.status is Status.NEEDS_REVIEW
    assert w.provenance["title_original"]["source"] == "web"


def test_fills_empty_fields_and_notes_conflicts():
    w = Work(id="bm-7")
    w.set("year", "1901", "csv")
    works = {"bm-7": w}
    findings.apply(works, [{"target": "bm-7", "source_url": URL,
                            "set": {"title_original": "Busto de gitano", "year": "1902"}}])
    assert w.title_original == "Busto de gitano" and w.provenance["title_original"]["source"] == "web"
    assert w.year == "1901"  # existing value kept
    assert any("1902" in n for n in w.notes)  # disagreement surfaced for the reviewer


def test_web_finding_sends_auto_accepted_to_review_only_when_it_matters():
    w = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    findings.apply({"wd-Q1": w}, [{"target": "wikidata:Q1", "source_url": URL, "notes": ["page found"],
                                   "links": [{"url": "https://gac/1", "kind": "google_arts_culture"}]}])
    assert w.status is Status.AUTO_ACCEPTED and w.links  # a link alone changes no data
    findings.apply({"wd-Q1": w}, [{"target": "wikidata:Q1", "source_url": URL, "notes": ["dup?"], "needs_review": True}])
    assert w.status is Status.NEEDS_REVIEW


def test_confirmed_record_only_gets_links_and_notes():
    w = Work(id="bm-1", title_original="Right", status=Status.CONFIRMED)
    findings.apply({"bm-1": w}, [{"target": "bm-1", "source_url": URL, "set": {"title_original": "Wrong"},
                                  "links": [{"url": "https://m/1", "kind": "lender_page"}]}])
    assert w.title_original == "Right" and w.status is Status.CONFIRMED
    assert w.links[0]["source"] == "web" and URL in w.links[0]["via"]


def test_missing_target_reported():
    assert findings.apply({}, [{"target": "wikidata:Q404", "source_url": URL}]) == ["MISSING target wikidata:Q404"]


def test_gaps_exhibition_first():
    works = {
        "wd-Q1": Work(id="wd-Q1", wikidata_id="Q1"),
        "bm-1": Work(id="bm-1", exhibited_in="barcelona-moderna"),
        "wd-Q2": Work(id="wd-Q2", wikidata_id="Q2",
                      images=[Image(url="u", kind="commons", width_px=4000, height_px=3000)]),
    }
    g = findings.gaps(works)
    assert [x["id"] for x in g] == ["bm-1", "wd-Q1"]
    assert g[0]["reasons"] == ["no wikidata match", "no image"]


def test_lender_page_and_wikidata_values_keep_auto_accepted_web_values_do_not():
    w = Work(id="wd-Q1", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    findings.apply({"wd-Q1": w}, [{"target": "wikidata:Q1", "source": "museum", "source_url": URL,
                                   "set": {"title_original": "Granadina"}},
                                  {"target": "wikidata:Q1", "source": "wikidata", "source_url": URL,
                                   "set": {"copyright_note": "copyrighted"}}])
    assert w.status is Status.AUTO_ACCEPTED
    assert w.provenance["title_original"]["source"] == "museum"
    findings.apply({"wd-Q1": w}, [{"target": "wikidata:Q1", "source": "llm", "source_url": URL,
                                   "set": {"medium": "oil"}}])
    assert w.status is Status.AUTO_ACCEPTED and w.provenance["medium"]["source"] == "llm"  # flagged, not reviewed
    findings.apply({"wd-Q1": w}, [{"target": "wikidata:Q1", "source": "web", "source_url": URL,
                                   "set": {"year": "1914"}}])
    assert w.status is Status.NEEDS_REVIEW


def test_new_record_from_lender_page_is_auto_accepted_never_confirmed():
    works = {}
    findings.apply(works, [{"new": {"id": "web-y", "artist": "Joaquim Mir", "title_original": "T"},
                            "source": "museum", "source_url": URL}])
    assert works["web-y"].status is Status.AUTO_ACCEPTED


def test_llm_same_as_record_folds_into_that_record():
    a = Work(id="commons-1", title_original="El Codonyer. Alforja", status=Status.AUTO_ACCEPTED)
    b = Work(id="bc-mir-alforja-4", title_original="El codonyer, Alforja", status=Status.AUTO_ACCEPTED)
    works = {w.id: w for w in (a, b)}
    log = findings.apply(works, [{"target": "bc-mir-alforja-4", "source": "llm", "source_url": URL,
                                  "suggest": {"kind": "same_as", "record": "commons-1", "reason": "same title"}}])
    assert log == ["merged bc-mir-alforja-4 into commons-1"] and list(works) == ["commons-1"]
    assert a.merged_from == ["bc-mir-alforja-4"]


def test_llm_keep_undoes_an_llm_exclusion_but_not_a_persons():
    a = Work(id="commons-2", title_original="Retrat de Joan Brull", status=Status.AUTO_ACCEPTED)
    a.set("excluded", "photo of the artist", "llm")
    a.suggestion = {"kind": "not_a_work", "source": "llm", "applied": "auto"}
    b = Work(id="commons-3", title_original="Foto", status=Status.AUTO_ACCEPTED)
    b.set("excluded", "duplicate", "human")
    works = {w.id: w for w in (a, b)}
    findings.apply(works, [{"target": t, "source": "llm", "source_url": URL,
                            "suggest": {"kind": "keep", "reason": "a portrait by the artist"}}
                           for t in ("commons-2", "commons-3")])
    assert a.excluded is None and a.provenance["excluded"]["source"] == "llm"
    assert b.excluded == "duplicate"
