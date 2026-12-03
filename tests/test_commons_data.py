from raisonne import commons_data
from raisonne.model import Image, Status, Work


def test_clean_title_takes_the_label_in_catalan_first():
    assert commons_data.clean_title('Catalan: La nena de la clavellina label QS:Lca,"La nena de la clavellina"') == "La nena de la clavellina"
    assert commons_data.clean_title('Marina label QS:Len,"Marina" label QS:Luk,"Морський краєвид"') == "Marina"
    assert commons_data.clean_title('Mariscadoras label QS:Les,"Mariscadoras"') == "Mariscadoras"
    assert commons_data.clean_title("ca:Novel·la romàntica") == "Novel·la romàntica"
    assert commons_data.clean_title("Paisatge") == "Paisatge"
    assert commons_data.clean_title(None) is None


def _ent(p6243=None, caption=None):
    e = {"statements": {}}
    if p6243:
        e["statements"]["P6243"] = [{"mainsnak": {"datavalue": {"value": {"id": p6243}}}}]
    if caption:
        e["labels"] = {"ca": {"value": caption}}
    return e


def test_digital_representation_folds_into_the_same_painters_record():
    wd = Work(id="wd-Q1", artist="Isidre Nonell", wikidata_id="Q1", title_original="Gitana de perfil",
              status=Status.AUTO_ACCEPTED)
    c = Work(id="commons-10", artist="Isidre Nonell", title_original="Profile of a Gypsy", status=Status.NEEDS_REVIEW,
             images=[Image(url="https://upload.wikimedia.org/x/G.jpg", kind="commons")])
    other = Work(id="commons-11", artist="Ramon Casas", status=Status.NEEDS_REVIEW)
    new = Work(id="commons-12", artist="Isidre Nonell", status=Status.NEEDS_REVIEW)
    works = {w.id: w for w in [wd, c, other, new]}
    log = commons_data.apply(works, {"M10": _ent("Q1"), "M11": _ent("Q1"), "M12": _ent("Q9")})
    assert "commons-10" not in works and wd.images and "commons-10" in wd.merged_from
    assert "commons-11" in works and not works["commons-11"].wikidata_id     # another painter: not the same work
    assert works["commons-12"].wikidata_id == "Q9" and log["folded"] == 1 and log["linked"] == 1


def test_captions_give_descriptions_and_publication_years_but_never_touch_confirmed():
    a = Work(id="commons-20", artist="Lluïsa Vidal", status=Status.NEEDS_REVIEW)
    b = Work(id="commons-21", artist="Lluïsa Vidal", status=Status.CONFIRMED, title_original='X label QS:Lca,"Y"')
    works = {w.id: w for w in [a, b]}
    cap = "Lo noy del gos de Lluïsa Vidal i Puig a Feminal nº 3 (30/6/1907)"
    commons_data.apply(works, {"M20": _ent(caption=cap), "M21": _ent(caption=cap)})
    assert a.description == cap and a.year == "published 1907" and a.provenance["year"]["source"] == "commons"
    assert b.description is None and b.title_original == 'X label QS:Lca,"Y"'
