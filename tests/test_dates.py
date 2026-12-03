import pytest

from raisonne import catalog, dates, suggestions
from raisonne.commons_data import qs_date
from raisonne.model import Status, Work

LIFE = {"Claude Monet": (1840, 1926)}


@pytest.mark.parametrize("text,expected", [
    ("1880", ("1880", "1880", "year", False, False)),
    ("2 February 1880", ("1880-02-02", "1880-02-02", "day", False, False)),
    ("1888-07", ("1888-07", "1888-07", "month", False, False)),
    ("c. 1903", ("1903", "1903", "year", True, False)),
    ("1885–87", ("1885", "1887", "year", False, False)),
    ("1924-1927?", ("1924", "1927", "year", False, True)),
    ("1918, 1923-1924", ("1918", "1924", "year", False, False)),
    ("192-?", ("1920", "1929", "decade", False, True)),
    ("First quarter of the 20th century", ("1901", "1925", "century", False, False)),
    ("Barcelona, 1894", ("1894", "1894", "year", False, False)),
])
def test_parse(text, expected):
    d = dates.parse(text)
    assert (d["earliest"], d["latest"], d["precision"], d["circa"], d["uncertain"]) == expected


def test_parse_failures_are_none():
    assert dates.parse("undatiert") is None and dates.parse("") is None


def lavacourt(year="1800", src="web"):
    w = Work(id="wplist-claude-monet-w-575", artist="Claude Monet", status=Status.AUTO_ACCEPTED)
    w.set("year", year, src)
    return w


def test_merge_keeps_a_disagreeing_year_as_an_alternative():
    works = {"a": lavacourt("1880", "wikidata")}
    works["a"].id = "a"
    inc = Work(id="a", artist="Claude Monet")
    inc.set("year", "1800", "web")
    catalog.merge(works, inc)
    assert works["a"].year == "1880" and works["a"].year_alt[0]["value"] == "1800"
    again = Work(id="a", artist="Claude Monet")
    again.set("year", "1880–81", "web")   # overlapping: not a disagreement
    catalog.merge(works, again)
    assert len(works["a"].year_alt) == 1


def test_impossible_year_is_replaced_by_a_possible_alternative_and_stays_out():
    w = lavacourt()
    dates.add_alt(w, "1880", "commons", via="https://commons.wikimedia.org/wiki/File:Monet_w575.jpg")
    log = dates.apply({w.id: w}, LIFE)
    assert log["corrected"] == 1 and w.year == "1880" and w.provenance["year"]["source"] == "commons"
    assert [a for a in w.year_alt if a.get("rejected")][0]["value"] == "1800"
    assert any(n.startswith("Date corrected: '1800'") for n in w.notes)
    # a re-run of the list does not bring 1800 back
    works = {w.id: w}
    inc = Work(id=w.id, artist="Claude Monet")
    inc.set("year", "1800", "web")
    catalog.merge(works, inc)
    assert w.year == "1880"


def test_no_correction_without_a_single_possible_value():
    w = lavacourt()
    dates.add_alt(w, "1880", "commons")
    dates.add_alt(w, "1882", "llm")
    dates.apply({w.id: w}, LIFE)
    assert w.year == "1800"


def test_a_finding_correct_only_adds_an_alternative():
    w = lavacourt()
    suggestions.apply(w, {"kind": "keep", "correct": {"year": "1880"}, "via": "https://x.test", "reason": "typo"}, "llm")
    assert w.year == "1800" and w.year_alt[0]["source"] == "llm"
    dates.apply({w.id: w}, LIFE)
    assert w.year == "1880" and w.provenance["year"]["source"] == "llm"


def test_a_day_date_inside_the_year_is_kept_and_shown():
    w = lavacourt("1880", "wikidata")
    assert dates.precise("1880-02-02", "commons", w)
    dates.apply({w.id: w}, LIFE)
    assert w.date["precision"] == "day" and dates.display(w.year, w.date) == "2 February 1880"
    assert not dates.precise("1882-02-02", "commons", w)   # outside the year: not taken


def test_unreadable_year_gets_a_note():
    w = lavacourt("undated")
    dates.apply({w.id: w}, LIFE)
    assert w.date is None and "Date not understood: 'undated'" in w.notes


def test_commons_quickstatements_date():
    assert qs_date('2 February 1880<div>date QS:P571,+1880-02-02T00:00:00Z/11</div>') == ("1880", "1880-02-02")
    assert qs_date("QS:P571,+1880-00-00T00:00:00Z/8") == ("1880s", None)
    assert qs_date("about 1880") is None


@pytest.mark.parametrize("text,expected", [
    ("1890-91", ("1890", "1891", "year")), ("1901-02", ("1901", "1902", "year")),
    ("1888-07", ("1888-07", "1888-07", "month")), ("1880-02-02", ("1880-02-02", "1880-02-02", "day")),
])
def test_ranges_are_not_read_as_months(text, expected):
    d = dates.parse(text)
    assert (d["earliest"], d["latest"], d["precision"]) == expected


def test_a_stated_month_is_exact():
    w = lavacourt("1901", "wikidata")
    assert dates.precise("1901-02", "wikidata", w) and w.date["precision"] == "month"


@pytest.mark.parametrize("text,expected", [
    ("March-April 1885", ("1885-03", "1885-04", "month")),
    ("December 1884-May 1885", ("1884-12", "1885-05", "month")),
    ("May 1888", ("1888-05", "1888-05", "month")),
])
def test_month_ranges(text, expected):
    d = dates.parse(text)
    assert (d["earliest"], d["latest"], d["precision"]) == expected
