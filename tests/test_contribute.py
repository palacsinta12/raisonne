from raisonne import contribute, dates
from raisonne.model import Image, Status, Work

LIFE = {"Claude Monet": (1840, 1926)}


def wd_record():
    w = Work(id="wd-Q28777021", artist="Claude Monet", wikidata_id="Q28777021", status=Status.AUTO_ACCEPTED,
             title_original="Water Lilies and Japanese Bridge")
    w.set("year", "2012", "wikidata")
    dates.add_alt(w, "1899", "llm", via="https://commons.wikimedia.org/wiki/File:X.jpg", reason="Princeton: 1899")
    dates.apply({w.id: w}, LIFE)
    return w


def test_a_corrected_wikidata_date_becomes_a_ready_contribution():
    w = wd_record()
    (e,) = contribute.collect({w.id: w}, {})
    assert (e["kind"], e["destination"], e["target"], e["current"], e["proposed"]) == \
        ("wrong_date", "wikidata", "Q28777021", "2012", "1899")
    assert e["quickstatements"] == ["-Q28777021|P571|+2012-00-00T00:00:00Z/9",
                                    'Q28777021|P571|+1899-00-00T00:00:00Z/9|S854|"https://commons.wikimedia.org/wiki/File:X.jpg"']
    assert any("Princeton" in x["text"] for x in e["evidence"])


def test_a_wikipedia_list_date_goes_to_the_list_page():
    w = Work(id="wplist-claude-monet-w-575", artist="Claude Monet", status=Status.AUTO_ACCEPTED,
             links=[{"url": "https://en.wikipedia.org/wiki/List_of_paintings_by_Claude_Monet", "kind": "reference"}])
    w.set("year", "1800", "web")
    dates.add_alt(w, "1880", "commons", via="https://commons.wikimedia.org/wiki/File:Monet_w575.jpg")
    dates.apply({w.id: w}, LIFE)
    (e,) = contribute.collect({w.id: w}, {})
    assert (e["destination"], e["target"], e["current"], e["proposed"]) == \
        ("wikipedia", "List of paintings by Claude Monet", "1800", "1880")


def test_sizes_and_duplicates_from_the_fact_check():
    a = Work(id="wd-Q1", artist="Claude Monet", wikidata_id="Q1", status=Status.AUTO_ACCEPTED)
    a.set("dimensions_cm", "1.91 x 2.48", "wikidata")
    b = Work(id="wd-Q2", artist="Claude Monet", wikidata_id="Q2", status=Status.AUTO_ACCEPTED)
    fc = {"works": [{"id": "wd-Q1", "check": "size", "message": "size 1.91 x 2.48 cm"},
                    {"id": "wd-Q1", "check": "possible_duplicate", "message": "possibly the same work as wd-Q2 (same title, year and size)"},
                    {"id": "wd-Q2", "check": "possible_duplicate", "message": "possibly the same work as wd-Q1 (same title, year and size)"}]}
    items = contribute.collect({"wd-Q1": a, "wd-Q2": b}, fc)
    assert sorted(e["kind"] for e in items) == ["possible_duplicate", "wrong_size"]   # one entry per pair


def test_owner_status_is_kept_and_vanished_entries_become_obsolete():
    w = wd_record()
    first = contribute.merge(contribute.collect({w.id: w}, {}), [], "2026-12-01")
    first[0]["status"], first[0]["comment"] = "submitted", "edited on Wikidata"
    again = contribute.merge(contribute.collect({w.id: w}, {}), first, "2026-12-02")
    assert again[0]["status"] == "submitted" and again[0]["comment"] == "edited on Wikidata"
    assert again[0]["first_seen"] == "2026-12-01" and again[0]["last_seen"] == "2026-12-02"
    first[0]["status"] = "open"
    gone = contribute.merge([], first, "2026-12-03")
    assert gone[0]["status"] == "obsolete"


def test_our_own_sources_are_not_contributions():
    w = Work(id="x", artist="Claude Monet", status=Status.AUTO_ACCEPTED)
    w.set("year", "1800", "csv")
    dates.add_alt(w, "1880", "commons")
    dates.apply({w.id: w}, LIFE)
    assert contribute.collect({w.id: w}, {}) == []


def test_number_formats_are_not_disagreements():
    assert contribute._nums(["97/129"]) == contribute._nums(["129, 97"]) == {"97", "129"}
    assert contribute._nums(["0873"]) == {"873"} and contribute._nums(["888r"]) == {"888"}
    assert contribute._nums(["236recto"]) == {"236"} and contribute._nums(["269a"]) == {"269a"}


def test_a_list_row_and_wikidata_numbering_one_image_differently(monkeypatch):
    from raisonne import wikidata
    from raisonne.discover import wikipedia_list
    w = Work(id="wd-Q19882917", artist="Camille Pissarro", wikidata_id="Q19882917", status=Status.AUTO_ACCEPTED,
             images=[Image(url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Pissarro_Hermitage.jpg", kind="commons")])
    monkeypatch.setattr(wikidata, "catalogue_numbers", lambda http, qid, cats: {"Q19882917": {"PDRS": ["121"]}})
    monkeypatch.setattr(wikipedia_list, "wikitext", lambda http, page: ("List of paintings by Camille Pissarro", "x"))
    monkeypatch.setattr(wikipedia_list, "parse_rows", lambda text, code, codes, slash: [
        {"file": "Pissarro Hermitage.jpg", "numbers": {"PDRS": ["120"]}},
        {"file": "Pissarro Hermitage.jpg", "numbers": {"PDRS": ["0121"]}}])   # the same number, formatted: no entry
    artists = {"Camille Pissarro": {"wikidata_id": "Q134741", "catalogues": [{"code": "PDRS", "wikidata_id": "Q22300190"}],
                                    "wikipedia_lists": [{"page": "List of paintings by Camille Pissarro", "code": "PDRS"}]}}
    items = contribute.number_disagreements(None, {w.id: w}, artists)
    assert sorted((e["destination"], e["current"]) for e in items) == [("wikidata", "121"), ("wikipedia", "120")]
    assert all(e["kind"] == "number_disagreement" and e["confidence"] == "low" for e in items)


def test_folded_wikidata_items_become_merge_proposals():
    w = Work(id="wd-Q21588810", artist="Camille Pissarro", wikidata_id="Q21588810", status=Status.AUTO_ACCEPTED,
             merged_from=["wd-Q78833007", "eu-123", "wd-Q21588810"])
    (e,) = contribute.collect({w.id: w}, {})
    assert (e["kind"], e["target"], e["proposed"], e["confidence"]) == ("duplicate_item", "Q78833007", "merge into Q21588810", "medium")
