from raisonne.discover import vgm
from raisonne.model import Status, Work

PAGE = """<html><h1>Lumber Sale</h1><div>Webstore</div><div><span>Lumber Sale</span>
<p>Vincent van Gogh (1853 - 1890), Nuenen, January 1884</p><p>charcoal or chalk, watercolour, on paper, 34.9 cm x 44.8 cm</p>
<p>Credits (obliged to state): Van Gogh Museum, Amsterdam</p><h2>Object data</h2><dl><dt>F-number</dt><dd>F1113</dd>
<dt>JH-number</dt><dd>JH0438</dd><dt>Object number</dt><dd>d0367V1962</dd><dt>Dimensions</dt><dd>34.9 cm x 44.8 cm</dd></dl></html>"""


class FakeHttp:
    def __init__(self, pages):
        self.pages = pages

    def get_text(self, url, check_robots=False):
        if url not in self.pages:
            raise RuntimeError("404")
        return self.pages[url]


def test_object_page_fields():
    assert vgm.parse_object(PAGE) == {"title": "Lumber Sale", "artist": "Vincent van Gogh", "place": "Nuenen", "date": "January 1884",
                                      "medium": "charcoal or chalk, watercolour, on paper", "size": "34.9 x 44.8",
                                      "numbers": {"F": ["1113"], "JH": ["438"]}}


def test_numbers_go_to_the_linked_record_or_a_new_museum_record():
    linked = Work(id="wd-1", artist="Vincent van Gogh", status=Status.AUTO_ACCEPTED,
                  links=[{"url": "http://www.vangoghmuseum.nl/nl/collectie/d0367V1962"}])
    works = {"wd-1": linked}
    http = FakeHttp({vgm.BASE + "d0367V1962": PAGE, vgm.BASE + "d0005V1962": PAGE.replace("F1113", "F1205").replace("JH0438", "JH0711")})
    new, numbered = vgm.discover(http, works, "post-impressionism", ["d0367V1962", "d0005V1962", "d9999V1962"])
    assert numbered == 1 and linked.catalogue_numbers == {"F": ["1113"], "JH": ["438"]}
    assert [w.id for w in new] == ["vgm-d0005v1962"] and new[0].status is Status.NEEDS_REVIEW
    assert new[0].provenance["title_original"]["source"] == "museum" and new[0].catalogue_numbers == {"F": ["1205"], "JH": ["711"]}
