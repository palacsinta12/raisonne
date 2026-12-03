import pytest

from raisonne import factcheck
from raisonne.model import ConfirmationNotAllowed, Image, Status, Work

PROFILES = {"Joaquim Mir": {"born": "1873", "died": "1940"}, "Ramon Casas": {"born": "1866", "died": "1932"}}


def _w(id, **kw):
    kw.setdefault("artist", "Joaquim Mir")
    kw.setdefault("status", Status.AUTO_ACCEPTED)
    return Work(id=id, **kw)


def test_dates_outside_a_painters_working_life_are_strong():
    works = {w.id: w for w in [_w("late", year="1950"), _w("early", year="1875"), _w("ok", year="1890s"),
                                _w("century", year="20th century"), _w("posthumous-ok", year="1941")]}
    found = {f["id"]: f for f in factcheck.check_works(works, PROFILES)}
    assert found["late"]["check"] == "after_death" and found["late"]["severity"] == "strong"
    assert found["early"]["check"] == "too_early"
    assert "ok" not in found and "century" not in found and "posthumous-ok" not in found


def test_one_item_or_image_on_two_painters():
    img = Image(url="https://upload.wikimedia.org/a/b/Same.jpg", kind="commons")
    works = {"a": _w("a", wikidata_id="Q1", images=[img]), "b": _w("b", artist="Ramon Casas", wikidata_id="Q1", images=[img])}
    checks = sorted(f["check"] for f in factcheck.check_works(works, PROFILES))
    assert checks == ["shared_image", "shared_image", "shared_item", "shared_item"]


def test_soft_checks_sizes_titles_and_file_names():
    works = {"s": _w("s", dimensions_cm="2000 x 30"),
             "t": _w("t", created_in="Paris"),
             "f": _w("f", images=[Image(url="https://upload.wikimedia.org/x/Ramon_Casas_-_Retrat.jpg", kind="commons")])}
    found = {f["id"]: f for f in factcheck.check_works(works, PROFILES, {"t": {"name": "Granada"}})}
    assert found["s"]["check"] == "size" and found["s"]["severity"] == "check"
    assert found["t"]["check"] == "place_vs_title"
    assert found["f"]["check"] == "image_names_other" and "Ramon Casas" in found["f"]["message"]
    own = {"o": _w("o", artist="Ramon Casas", images=[Image(
        url="https://upload.wikimedia.org/x/Santiago_Rusi%C3%B1ol_y_Ramon_Casas.jpg", kind="commons")])}
    assert factcheck.check_works(own, {**PROFILES, "Santiago Rusiñol": {}}) == []   # names its own painter too


def test_apply_notes_and_reviews_only_strong_and_never_touches_confirmed():
    late = _w("late", year="1950")
    conf = _w("conf", year="1950", status=Status.CONFIRMED)
    soft = _w("soft", dimensions_cm="2000 x 30")
    stale = _w("stale", notes=["Fact check: something old", "a normal note"])
    works = {w.id: w for w in [late, conf, soft, stale]}
    found = factcheck.check_works(works, PROFILES)
    factcheck.apply(works, found)
    assert late.status is Status.NEEDS_REVIEW and late.notes[0].startswith("Fact check: dated 1950")
    assert conf.status is Status.CONFIRMED
    assert soft.status is Status.AUTO_ACCEPTED and soft.notes
    assert stale.notes == ["a normal note"]
    with pytest.raises(ConfirmationNotAllowed):
        late.set_status(Status.CONFIRMED)


def test_artist_checks_compare_wikipedia_leads_and_double_birthplaces():
    leads = {"Joaquim Mir": {"en": "Joaquin Mir Trinxet (Barcelona 6 January 1873 – 8 April 1941) was a painter."}}
    out = factcheck.check_artists(PROFILES, leads, {"Joaquim Mir": {"born": ["Barcelona", "Olot"]}})
    msgs = [o["message"] for o in out]
    assert "Wikidata says died 1940, Wikipedia (en) says 1941" in msgs
    assert any("2 places of born" in m for m in msgs)


def test_possible_duplicates_are_soft_and_skip_prints():
    a = _w("a", title_original="Jardins del Generalife", year="1909", dimensions_cm="107 x 87", category=["painting"])
    b = _w("b", title_original="Jardins del Generalife (Museu)", year="1909", dimensions_cm="107 x 87.5", category=["painting"])
    c = _w("c", title_original="Antiqvarivm", year="1902", dimensions_cm="70 x 48", category=["print"])
    d = _w("d", title_original="Antiqvarivm", year="1902", dimensions_cm="70 x 48", category=["print"])
    e = _w("e", title_original="Jardins del Generalife", year="1920", dimensions_cm="107 x 87", category=["painting"])
    found = factcheck.check_works({w.id: w for w in [a, b, c, d, e]}, PROFILES)
    dup = sorted((f["id"], f["severity"]) for f in found if f["check"] == "possible_duplicate")
    assert dup == [("a", "check"), ("b", "check")]


def test_duplicate_check_ignores_items_told_apart_and_nested_places():
    a = _w("a", title_original="Figura (inv 001)", wikidata_id="Q1", year="1900", dimensions_cm="30 x 20", category=["drawing"])
    b = _w("b", title_original="Figura (inv 002)", wikidata_id="Q2", year="1900", dimensions_cm="30 x 20", category=["drawing"])
    assert not factcheck.check_works({"a": a, "b": b}, PROFILES)
    out = factcheck.check_artists({"Joaquim Mir": {}}, {}, {"Joaquim Mir": {"died": [("Auvers", 49.07, 2.17), ("Auberge", 49.071, 2.171)]}})
    assert out == []


def test_versions_in_two_museums_are_not_duplicates():
    a = _w("a", title_original="Dr Gachet", year="1890", dimensions_cm="67 x 56", lender="Musée d'Orsay", category=["painting"])
    b = _w("b", title_original="Dr Gachet", year="1890", dimensions_cm="67 x 56", lender="Städel Museum", category=["painting"])
    c = _w("c", title_original="Dr Gachet", year="1890", dimensions_cm="67 x 56", category=["painting"])
    ids = sorted(f["id"] for f in factcheck.check_works({w.id: w for w in [a, b, c]}, PROFILES))
    assert ids == ["a", "b", "c", "c"]    # c (no holder) may be either; a and b are two versions


def test_a_decision_that_weighed_a_strong_finding_is_not_reopened():
    seen = _w("seen", year="1950")
    seen.suggestion = {"kind": "keep", "applied": "auto", "factcheck_ok": ["after_death"]}
    other = _w("other", year="1950")
    other.suggestion = {"kind": "keep", "applied": "auto", "factcheck_ok": ["too_early"]}
    works = {w.id: w for w in [seen, other]}
    factcheck.apply(works, factcheck.check_works(works, PROFILES))
    assert seen.status is Status.AUTO_ACCEPTED and seen.notes[0].startswith("Fact check: dated 1950")
    assert other.status is Status.NEEDS_REVIEW


def test_different_catalogue_raisonne_numbers_are_not_duplicates():
    a = _w("a", title_original="Head of a Woman", year="1885", dimensions_cm="43.8 x 30", category=["painting"],
           catalogue_numbers={"JH": ["724"], "F": ["69"]})
    b = _w("b", title_original="Head of a Woman", year="1885", dimensions_cm="43 x 30", category=["painting"],
           catalogue_numbers={"JH": ["722"]})
    c = _w("c", title_original="Head of a Woman", year="1885", dimensions_cm="43 x 30", category=["painting"])
    found = factcheck.check_works({w.id: w for w in [a, b, c]}, PROFILES)
    dup = sorted(f["id"] for f in found if f["check"] == "possible_duplicate")
    assert dup == ["a", "b", "c", "c"]          # a-b told apart by JH; c (no number) may still be either
