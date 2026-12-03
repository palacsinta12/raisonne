from raisonne.discover import wikipedia_list as wl
from raisonne.model import Status, Work

WORKS = """{| class="wikitable sortable"
|-
! Image,<br>Title
! Date
! Current location
! Created in
! Medium,<br>Dimensions
! No.
|-
|[[File:Stilleven met kool.jpg|''[[Early works of Vincent van Gogh|Still Life with Cabbage and Clogs]]''|thumb|center]]
|November–December 1881
|[[Van Gogh Museum]], Amsterdam
|[[The Hague]]
|Oil on paper on panel<br>34 x 55 cm
|F 1<br>JH 81
|-
|[[File:Girl.jpg|{{ill|Girl in the Woods (van Gogh)|qid=Q26234206|lt=''Girl in the Woods''}}|thumb|center]]
|August 1882
|Private collection
|The Hague
|Oil on canvas on panel<br>34.7 x 47.3 cm
|F 8a<br>JH 180
|}"""

DRAWINGS = """{| class="wikitable sortable"
|-
! Image
! Title
! Date
! Current location
! Created in
! Catalogue No.
|-
|[[File:Before the hearth.jpg|150px]]
|''Before the Hearth''
|January 1881
|[[Van Gogh Museum]], Amsterdam
|Brussels
|JH Juv. 16
|-
|[[File:Sketch f 0874r.jpg|150px]]
|''Sketch of a Landscape with Factories''
|May 1881
|[[St Louis Art Museum]]
|Etten
|F 874r
|}"""


def test_rows_from_both_table_layouts():
    a, b = wl.parse_rows(WORKS)
    assert a == {"file": "Stilleven met kool.jpg", "title": "Still Life with Cabbage and Clogs", "date": "November–December 1881",
                 "holder": "Van Gogh Museum, Amsterdam", "place": "The Hague", "medium": "Oil on paper on panel",
                 "size": "34 x 55", "numbers": {"F": ["1"], "JH": ["81"]}}
    assert b["title"] == "Girl in the Woods" and b["numbers"] == {"F": ["8a"], "JH": ["180"]}
    c, d = wl.parse_rows(DRAWINGS)
    assert c["title"] == "Before the Hearth" and c["numbers"] == {"JH": ["Juv. 16"]} and c["medium"] is None
    assert d["numbers"] == {"F": ["874r"]} and d["holder"] == "St Louis Art Museum"


def test_only_rows_with_numbers_nobody_holds_become_web_records(monkeypatch):
    monkeypatch.setattr(wl, "wikitext", lambda http, page: ("List of works by Vincent van Gogh", WORKS))
    monkeypatch.setattr(wl, "images_for_files", lambda http, files, **kw: [])
    works = {"wd-1": Work(id="wd-1", artist="Vincent van Gogh", catalogue_numbers={"JH": ["81"]})}
    out = wl.discover(None, "Vincent van Gogh", ["List of works by Vincent van Gogh"], ["JH", "F"], works, "post-impressionism")
    assert [w.id for w in out] == ["wplist-vincent-van-gogh-jh-180"]
    w = out[0]
    assert w.status is Status.NEEDS_REVIEW and w.provenance["title_original"]["source"] == "web"
    assert w.catalogue_numbers == {"F": ["8a"], "JH": ["180"]} and w.dimensions_cm == "34.7 x 47.3"


SEURAT = """{| class="wikitable sortable"
!Image
!Year<br>Title
!Location
!No.{{sfn|Courtion|1980}}<br>H x W in cm<br>Wikimedia
|-
|
|1859<br>Born in Paris
|-
|[[File:Seurat Angelica.jpg|frameless|center|upright=.7]]
|1878<br>''Angélique''{{sfn|Courtion|1980|p=12}}
|Norton Simon Museum, Pasadena
|001<br>81.4 × 65<br>[[c:category:Angelica by Georges Seurat|More images]]
|}"""


def test_four_column_layout_reads_the_bare_number_as_the_given_catalogue():
    (r,) = wl.parse_rows(SEURAT, "C")
    assert r == {"file": "Seurat Angelica.jpg", "title": "Angélique", "date": "1878", "holder": "Norton Simon Museum, Pasadena",
                 "place": None, "medium": None, "size": "81.4 x 65", "numbers": {"C": ["1"]}}


def test_fold_adds_up_numbers_of_different_catalogues():
    from raisonne import catalog
    keep = Work(id="wd-1", artist="Georges Seurat", catalogue_numbers={"DR": ["1"]}, status=Status.AUTO_ACCEPTED)
    other = Work(id="wplist-x", artist="Georges Seurat", catalogue_numbers={"C": ["1"]})
    works = {w.id: w for w in (keep, other)}
    catalog.fold(works, keep, other)
    assert keep.catalogue_numbers == {"DR": ["1"], "C": ["1"]} and "wplist-x" not in works


CEZANNE = """{| class="wikitable sortable" style="background:#ffffff"
! Image !! width=350 px| Title !! Year !! Dimensions !! width=270 px| Location !! Cat. No.
|-
|[[File:Cezanne FWN 2-TA.jpg|frameless|center|upright=.9]]
|''Landscape with Mill''
|c. 1860
|28 × 35.5 cm
|Private collection
|V 28<br />R 17<br />FWN 2-TA
|}"""


def test_columns_are_placed_by_the_header_row():
    (r,) = wl.parse_rows(CEZANNE, None, ["R", "FWN", "V"])
    assert r == {"file": "Cezanne FWN 2-TA.jpg", "title": "Landscape with Mill", "date": "c. 1860", "holder": "Private collection",
                 "place": None, "medium": None, "size": "28 x 35.5", "numbers": {"V": ["28"], "R": ["17"], "FWN": ["2-TA"]}}


GAUGUIN = """{| class="sortable wikitable"
|+ Gauguin's paintings from the period 1873-1885, by year
!scope="col" class="unsortable"| Image
!scope="col"| Title
!scope="col"| Year
!scope="col"| Location
!scope="col"| Dimensions&nbsp;({{abbr|cm.|centimeters}})
!scope="col"| {{abbr|Cat. no.|Catalogue number}}<br />Medium
|-
|[[File:Gauguin Chemin.jpg|frameless|center|upright=.6]]
|''Path in the Forest''
|1873
|Private collection
|
|W. 4/5<br>S. 2
|}"""


def test_dotted_codes_and_a_second_catalogue_after_a_slash():
    (r,) = wl.parse_rows(GAUGUIN, None, ["W", "W2002", "S"], {"W": "W2002"})
    assert r["title"] == "Path in the Forest" and r["numbers"] == {"W": ["4"], "W2002": ["5"], "S": ["2"]}


SIGNAC = """{| class="wikitable sortable"
!Image<br>Title in French{{sfn|vasari|2023}}
!Year{{sfn|vasari|2023}}<br>Title in English
![[#Museums|Museums]]
!Catalogue Number{{sfn|vasari|2023}}<br>Wikimedia
|-
|[[File:Signac - Asnieres, study, 1882, FC 5.jpg |thumb |center |upright=.7|''Etude Asnieres (bateau-lavoir)'']]
|1882<br>Asnieres<br>''Study''
|Suzuki Fine Art Corporation, London
|005<br>[[c:Category: Asnieres, study by Paul Signac |More images]]
|}"""


def test_four_column_layout_with_the_title_in_the_image_caption():
    (r,) = wl.parse_rows(SIGNAC, "FC")
    assert r["title"] == "Etude Asnieres (bateau-lavoir)" and r["date"] == "1882" and r["place"] == "Asnieres"
    assert r["holder"] == "Suzuki Fine Art Corporation, London" and r["numbers"] == {"FC": ["5"]}


MONET = """{| class="sortable wikitable" style="margin-left:0.5em; text-align:left"
! Image<br />Title !! Year  !! Location !! Dimensions&nbsp;({{abbr|cm.|centimeters}}) !! {{abbr|Cat. no.|Category number}}<br />Medium
|-
|[[File:Monet Veduta di Rouelles.jpg|thumb|center|upright=.9|''[[View from Rouelles|View at Rouelles, Le Havre]]'']]
|1858
|Marunuma Art Park, [[Asaka, Saitama|Asaka]]<ref>{{Cite web|title=Green Field}}</ref>
|46 × 65
|W.1
|-
|''Still Life''
|1859
|Unknown
|
|W.2
|-
|[[File:Monet - Paysage d'usines W5.jpg|thumb|center|upright=.9|''Landscape with Factories'']]
|1858–61
|Private collection
|22 × 40
|W.5<br />Oil on wood
|}"""


def test_monet_layout_image_and_title_in_one_column_and_numbers_after_a_dot():
    rows = wl.parse_rows(MONET, codes=["W"])
    assert [(r["file"], r["title"], r["numbers"], r["medium"], r["size"]) for r in rows] == [
        ("Monet Veduta di Rouelles.jpg", "View at Rouelles, Le Havre", {"W": ["1"]}, None, "46 x 65"),
        (None, "Still Life", {"W": ["2"]}, None, None),
        ("Monet - Paysage d'usines W5.jpg", "Landscape with Factories", {"W": ["5"]}, "Oil on wood", "22 x 40")]
    assert rows[0]["holder"] == "Marunuma Art Park, Asaka" and rows[1]["date"] == "1859"


CAILLEBOTTE = """{| class="sortable wikitable" style="margin-left:0.5em; text-align:left"
!  Image !! Name !! Year !!H x W (cm)!! Current Location !! Cat No
|-
|[[File:Caillebotte - Willows by the Yerres, circa 1872.jpg|120px]] ||''Willows by the Yerres'' <br /> ''(Saules au bord de l'Yerres)''||c.1872||31 x 40||Private collection||3
|-
|||''Après déjeuner''||||||||2
|-
|[[File:Caillebotte - Berhaut 1994, 159.png|120px]]||''Étude de rue, Paris''||||||||Private collection|159
|-
|[[File:Caillebotte - Berhaut 1994, 33a.png|120px]]||''Study''||||||||33a
|}"""


def test_caillebotte_layout_name_column_and_bare_numbers():
    rows = wl.parse_rows(CAILLEBOTTE, "B", ["B"])
    assert [(r["title"], r["numbers"]) for r in rows] == [
        ("Willows by the Yerres (Saules au bord de l'Yerres)", {"B": ["3"]}), ("Après déjeuner", {"B": ["2"]}),
        ("Étude de rue, Paris", {"B": ["159"]}), ("Study", {"B": ["33a"]})]
    assert rows[0]["size"] == "31 x 40" and rows[0]["date"] == "c.1872" and rows[0]["holder"] == "Private collection"
    assert rows[1]["file"] is None


PISSARRO = """{| class="sortable wikitable" style="margin-left:0.5em; text-align:left"
!  Image !! French Title !! English Title !! Year !!H × W (cm)!! Collection !! Cat No
|-
|[[File:Crique avec palmiers (Camille Pissarro) NGA 1985.64.29.jpg|frameless|upright=.7]]||''Crique avec palmiers''||''Creek with Palm Trees'' ||1856||24.5 × 32.2||[[National Gallery of Art]], Washington D.C. [https://www.nga.gov/collection/art-object-page.66427.html]||16
|}
{| class="sortable wikitable" style="margin-left:0.5em; text-align:left"
!  Image !! English Title !! Year !!H × W (cm)!! Collection !! Cat No
|-
|[[File:Camille Pissarro - Fox Hill, Upper Norwood (1870).jpg|frameless|upright=.7]]||''Fox Hill, Upper Norwood, effect of Snow''||1870||35.3 × 47.5||[[National Gallery]], London [https://www.nationalgallery.org.uk/x]||165
|}"""


def test_pissarro_layout_french_and_english_title_columns():
    rows = wl.parse_rows(PISSARRO, "PDRS", ["PDRS"])
    assert [(r["title"], r["numbers"], r["size"], r["holder"]) for r in rows] == [
        ("Creek with Palm Trees (Crique avec palmiers)", {"PDRS": ["16"]}, "24.5 x 32.2", "National Gallery of Art, Washington D.C."),
        ("Fox Hill, Upper Norwood, effect of Snow", {"PDRS": ["165"]}, "35.3 x 47.5", "National Gallery, London")]
