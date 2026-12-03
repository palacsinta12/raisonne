from raisonne import places, site
from raisonne.model import Work

NAMES = sorted(["Alforja", "Miravet", "Tarragona", "Sant Feliu de Guíxols", "Guíxols", "Sort", "Mallorca", "Les Planes"],
               key=len, reverse=True)


def test_title_place_reads_places_introduced_like_places():
    assert places.title_place("Carrer d'Alforja", NAMES) == "Alforja"
    assert places.title_place("Carrer d’Alforja", NAMES) == "Alforja"
    assert places.title_place("Alforja, Tarragona", NAMES) == "Alforja"           # the first one named
    assert places.title_place("Paisatge de Miravet", NAMES) == "Miravet"
    assert places.title_place("La platja de Sant Feliu de Guíxols", NAMES) == "Sant Feliu de Guíxols"
    assert places.title_place("Cala de Mallorca (study)", NAMES) == "Mallorca"


def test_title_place_ignores_common_words_and_names_inside_words():
    assert places.title_place("Bona sort", NAMES) is None                      # "Sort" is a stop word
    assert places.title_place("Paisatge de les planes", NAMES) is None         # lower case, and a stop word
    assert places.title_place("Miravetes", NAMES) is None                      # not a whole word
    assert places.title_place("Retrat de la senyora Mallorcana", NAMES) is None


def test_holder_ids_vote_from_history_labels():
    a = Work(id="a", lender="Secció de Dibuix; Drawing Section",
             history=[{"kind": "collection", "label": "Drawing Section", "wikidata_id": "Q23681659"},
                      {"kind": "owner", "label": "Museu Nacional d'Art de Catalunya", "wikidata_id": "Q861252"}])
    b = Work(id="b", lender="Museu Abelló",
             history=[{"kind": "collection", "label": "Museu Abelló", "wikidata_id": "Q3330297"}])
    c = Work(id="c", lender="Some written-differently name",
             history=[{"kind": "collection", "label": "The Museum", "wikidata_id": "Q1"}])
    d = Work(id="d", lender="Gone", excluded="duplicate",
             history=[{"kind": "collection", "label": "Gone", "wikidata_id": "Q2"}])
    ids = places.holder_ids({w.id: w for w in [a, b, c, d]})
    assert ids == {"Secció de Dibuix": "Q23681659", "Museu Abelló": "Q3330297", "Some written-differently name": "Q1"}


def test_made_in_prefers_wikidata_then_inventory_then_title():
    w = Work(id="wd-Q1", created_in="Paris", title_original="Carrer d'Alforja")
    assert site.made_in(w, {"wd-Q1": {"name": "Alforja"}}) == ("Paris", None)
    inv = Work(id="bc-mir-x-1", notes=["Biblioteca de Catalunya inventory, section Mallorca, p. 4"])
    assert site.made_in(inv, {}) == ("Mallorca", "inventory")
    t = Work(id="commons-5", title_original="Carrer d'Alforja")
    assert site.made_in(t, {"commons-5": {"place": "alforja", "name": "Alforja"}}) == ("Alforja", "title")
    assert site.made_in(Work(id="x"), {}) == (None, None)


def test_coord_reads_only_earth_coordinates():
    earth = {"claims": {"P625": [{"mainsnak": {"datavalue": {"value": {
        "latitude": 41.1234567, "longitude": 1.05, "globe": "http://www.wikidata.org/entity/Q2"}}}}]}}
    mars = {"claims": {"P625": [{"mainsnak": {"datavalue": {"value": {
        "latitude": 1, "longitude": 1, "globe": "http://www.wikidata.org/entity/Q111"}}}}]}}
    assert places._coord(earth) == (41.12346, 1.05)
    assert places._coord(mars) is None


def test_title_place_skips_people_portraits_and_ordinary_words():
    names = sorted(["Montserrat", "Carme", "Torrent", "Mollet"], key=len, reverse=True)
    assert places.title_place("Montserrat Casas", names) is None             # a woman's name and surname
    assert places.title_place("Montserrat", names) == "Montserrat"
    assert places.title_place("Retrat de Carme de Castellví", names) is None  # sitters, not places
    assert places.title_place("Torrent de Pareis", names) is None            # the gorge, not the town of Torrent
    assert places.title_place("Interior d'església de Sant Vicenç de Mollet", names) == "Mollet"


def test_holder_without_matching_label_uses_the_only_collection():
    two = Work(id="a", lender="Museu Goya", history=[
        {"kind": "collection", "label": "Musée d'Orsay", "wikidata_id": "Q23402"},
        {"kind": "collection", "label": "Goya Museum", "wikidata_id": "Q246821"}])
    assert places.holder_ids({"a": two}) == {}   # two collections: no guessing


def test_holder_line_listing_two_institutions_takes_the_first_named():
    w = Work(id="a", lender="Museu Goya; Goya Museum; Musée d'Orsay", history=[
        {"kind": "collection", "label": "Musée d'Orsay", "wikidata_id": "Q23402"},
        {"kind": "collection", "label": "Goya Museum", "wikidata_id": "Q246821"}])
    assert places.holder_ids({"a": w}) == {"Museu Goya": "Q246821"}


def test_made_in_falls_back_to_the_depicted_place():
    w = Work(id="wd-Q5", title_original="Le pont de Langlois")
    assert site.made_in(w, {}, {"wd-Q5": {"place": "q-Q1", "name": "Langlois Bridge"}}) == ("Langlois Bridge", "depicted")
    assert site.made_in(w, {"wd-Q5": {"name": "Arles"}}, {"wd-Q5": {"name": "Langlois Bridge"}}) == ("Arles", "title")
