from raisonne import enrich, site
from raisonne.model import Image, Status, Work


def _claim(qid, **quals):
    q = {p: [{"datavalue": {"value": {"time": f"+{y}-00-00T00:00:00Z"}}}] for p, y in quals.items()}
    return {"mainsnak": {"datavalue": {"value": {"id": qid}}}, "qualifiers": q}


def test_parse_work_history_dedupes_museum_and_drops_generic_descriptions():
    e = {"descriptions": {"ca": {"value": "obra del Museu Abelló"}},
         "claims": {"P195": [_claim("Q1")], "P127": [_claim("Q1"), _claim("Q9", P580="1905", P582="1930")],
                    "P608": [_claim("Q5", P585="1907")], "P180": [_claim("Q7")]}}
    p = enrich.parse_work(e)
    assert p["description"] is None
    assert [(h["kind"], h["id"], h["start"], h["end"]) for h in p["history"]] == [
        ("owner", "Q9", "1905", "1930"), ("collection", "Q1", None, None), ("exhibition", "Q5", "1907", None)]
    assert p["subject_ids"] == ["Q7"]
    assert enrich.parse_work({"descriptions": {"en": {"value": "landscape at dusk, study for a mural"}}})["description"]


def test_display_image_prefers_largest_browser_image_and_builds_source_urls():
    big_tif = Image(url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Big.tif", kind="commons", width_px=9000, height_px=7000)
    small = Image(url="https://upload.wikimedia.org/wikipedia/commons/c/cd/Small.jpg", kind="commons", width_px=800, height_px=600)
    eu = Image(url="https://app.coeli.cat/x/portraitMedia", kind="europeana", width_px=3000, height_px=2000)
    museum = Image(url="https://museum/x.jpg", kind="museum", width_px=20000, height_px=20000)
    w = Work(id="wd-Q1", images=[small, eu, big_tif, museum])
    img = site.display_image(w)
    assert img is big_tif  # museum (link-only) images are never displayed
    assert site.zoom_url(big_tif).endswith("Special:FilePath/Big.tif?width=3840")
    assert site.zoom_url(small) == small.url
    assert site.thumb_url(eu).startswith("https://api.europeana.eu/thumbnail/v2/url.json?uri=https%3A%2F%2Fapp.coeli.cat")


def test_build_data_flags_llm_records_and_skips_excluded():
    a = Work(id="bc-1", artist="Joaquim Mir", title_original="Primavera", year="1907-1908?", status=Status.AUTO_ACCEPTED,
             provenance={"title_original": {"source": "llm"}})
    b = Work(id="wd-Q2", artist="Joaquim Mir", title_original="La joia", year="1910", wikidata_id="Q2",
             images=[Image(url="https://upload.wikimedia.org/x/J.jpg", kind="commons", width_px=4000, height_px=3000,
                           license_text="Public domain")])
    c = Work(id="commons-3", artist="Joaquim Mir", excluded="duplicate")
    works = {w.id: w for w in [a, b, c]}
    works.update({f"wd-Q{i}": Work(id=f"wd-Q{i}", artist="Joaquim Mir") for i in range(10, 30)})
    data = site.build_data(works, {"Joaquim Mir": {"born": "1873", "image_file": "Mir.jpg"}})
    by_id = {e["id"]: e for e in data["works"]}
    assert "commons-3" not in by_id
    assert by_id["bc-1"]["flag"] and by_id["bc-1"]["yr"] == 1907 and "img" not in by_id["bc-1"]
    assert by_id["wd-Q2"]["img"]["tier"] == "good" and by_id["wd-Q2"]["img"]["lic"] == "Public domain"
    assert any(l["kind"] == "wikidata" for l in by_id["wd-Q2"]["links"])
    assert data["artists"][0]["name"] == "Joaquim Mir" and data["artists"][0]["with_image"] == 1


def test_display_title_drops_label_noise_and_history_is_shown_once():
    w = Work(id="wd-Q1", title_original="L'hort del rector (Museu Nacional d'Art de Catalunya, inv 026898-D)",
             history=[{"kind": "owner", "label": "MNAC", "start": "1911", "end": None},
                      {"kind": "collection", "label": "MNAC", "start": None, "end": None},
                      {"kind": "owner", "label": "Raimon Casellas", "start": None, "end": None}])
    assert site._title(w) == "L'hort del rector"
    assert site._title(Work(id="x", title_original="Paisatge inv 2229")) == "Paisatge"
    assert [h["label"] for h in site._history(w)] == ["MNAC", "Raimon Casellas"]


def test_parse_work_facets_and_wikipedia_link():
    e = {"claims": {"P31": [_claim("Q3305213")], "P186": [_claim("Q296955")], "P135": [_claim("Q1137432")],
                    "P136": [_claim("Q191163")], "P1071": [_claim("Q1492")]},
         "sitelinks": {"cawiki": {"title": "La joia"}, "eswiki": {"title": "La joya"}}}
    p = enrich.parse_work(e)
    assert p["facet_ids"] == {"category": ["Q3305213"], "materials": ["Q296955"], "movements": ["Q1137432"],
                              "genres": ["Q191163"], "created_in": ["Q1492"]}
    assert p["wiki"] == ("ca", "La joia")  # en first, then ca, then es


def test_kind_from_category_medium_or_source():
    assert site.kind(Work(id="wd-1", category=["painting"])) == "painting"
    assert site.kind(Work(id="wd-2", category=["poster"], materials=["paper"])) == "poster"
    assert site.kind(Work(id="eu-1", medium="Carbonet sobre paper")) == "drawing"
    assert site.kind(Work(id="bc-mir-x-1", title_original="[Carrer de l'Aleixar]")) == "painting"
    assert site.kind(Work(id="commons-9")) == "other"
    assert site.kind(Work(id="commons-10", medium="magazine illustration", category=["drawing"])) == "illustration"


def test_kind_matches_word_starts_only():
    assert site.kind(Work(id="commons-1", title_original="Voltants d'Olot")) == "other"
    assert site.kind(Work(id="commons-2", title_original="Pink sky")) == "other"
    assert site.kind(Work(id="eu-2", medium="Litografia sobre paper")) == "print"


def test_map_places_from_created_in_inventory_section_and_holder_variants():
    places = [
        {"id": "laleixar", "name": "L'Aleixar", "kind": "place", "city": "L'Aleixar", "lat": 41.2, "lon": 1.05, "aliases": [],
         "provenance": {"lat": {"source": "llm"}}},
        {"id": "paris", "name": "Paris", "kind": "place", "city": "Paris", "lat": 48.9, "lon": 2.35, "aliases": []},
        {"id": "h-mnac", "name": "Museu Nacional d'Art de Catalunya", "kind": "holder", "city": "Barcelona",
         "lat": 41.37, "lon": 2.15, "aliases": ["Drawing Section"]},
    ]
    a = Work(id="bc-mir-laleixar-1", artist="Joaquim Mir", title_original="El Vell Petaca",
             notes=["Biblioteca de Catalunya, 'Fotografies de reproduccions de quadres de Joaquim Mir' (2024), section L’Aleixar, p. 3"])
    b = Work(id="wd-Q2", artist="Joaquim Mir", created_in="Paris", lender="Drawing Section; Secció de Dibuix")
    c = Work(id="wd-Q3", artist="Joaquim Mir", created_in="metal", lender="Unknown Collection")
    data = site.build_data({w.id: w for w in [a, b, c]}, {}, places=places)
    by_id = {e["id"]: e for e in data["works"]}
    P = data["places"]
    assert P[by_id["bc-mir-laleixar-1"]["pm"]]["n"] == "L'Aleixar" and by_id["bc-mir-laleixar-1"]["pms"] == "inventory"
    assert P[by_id["bc-mir-laleixar-1"]["pm"]]["llm"] is True
    assert P[by_id["wd-Q2"]["pm"]]["n"] == "Paris" and "pms" not in by_id["wd-Q2"]
    assert P[by_id["wd-Q2"]["ph"]]["n"] == "Museu Nacional d'Art de Catalunya"
    assert "pm" not in by_id["wd-Q3"] and "ph" not in by_id["wd-Q3"]
    assert {p["id"] for p in P} == {"laleixar", "paris", "h-mnac"}  # only places some work uses


def test_places_file_is_consistent_and_never_confirmed():
    places = site.load_places()
    assert places
    keys = [(p["kind"], site._norm(n)) for p in places for n in [p["name"], *p["aliases"]]]
    assert len(keys) == len(set(keys)), "an alias points to two places"
    for p in places:
        assert -90 <= p["lat"] <= 90 and -180 <= p["lon"] <= 180 and p["kind"] in ("place", "holder")
        assert p["status"] != "confirmed" and p["provenance"]["lat"]["source"]


def _p571(time, precision, **quals):
    q = {}
    if "circa" in quals:
        q["P1480"] = [{"datavalue": {"value": {"id": "Q5727902"}}}]
    for prop, key in (("P1319", "lo"), ("P1326", "hi")):
        if key in quals:
            q[prop] = [{"datavalue": {"value": {"time": f"+{quals[key]}-00-00T00:00:00Z"}}}]
    return {"P571": [{"mainsnak": {"datavalue": {"value": {"time": time, "precision": precision}}}, "qualifiers": q}]}


def test_year_text_keeps_wikidata_precision():
    assert enrich.year_text(_p571("+1907-01-01T00:00:00Z", 11)) == "1907"
    assert enrich.year_text(_p571("+1907-00-00T00:00:00Z", 9, circa=True)) == "c. 1907"
    assert enrich.year_text(_p571("+1890-00-00T00:00:00Z", 8)) == "1890s"
    assert enrich.year_text(_p571("+1890-00-00T00:00:00Z", 8, lo=1893, hi=1897)) == "1893–1897"
    assert enrich.year_text(_p571("+1950-00-00T00:00:00Z", 7)) == "20th century"
    assert enrich.year_text({}) is None


def test_parse_years_reads_decades_and_centuries():
    from raisonne.match import parse_years
    assert parse_years("1890s") == (1890, 1899)
    assert parse_years("20th century") == (1901, 2000)
    assert parse_years("1893–1897") == (1893, 1897)


def test_site_builds_one_data_file_per_movement_and_an_index(tmp_path, monkeypatch):
    from raisonne import catalog, config, site
    from raisonne.model import Image, Status, Work
    (tmp_path / "a.toml").write_text('id = "a"\nkind = "movement"\nname = "A"\n[[artists]]\nname = "P"\nwikidata_id = "Q1"\ndiscover = true\n',
                                     encoding="utf-8")
    (tmp_path / "b.toml").write_text('id = "b"\nkind = "movement"\nname = "B"\n[[artists]]\nname = "R"\nwikidata_id = "Q2"\ndiscover = true\n',
                                     encoding="utf-8")
    (tmp_path / "c.toml").write_text('id = "c"\nkind = "exhibition"\nname = "C"\n[[artists]]\nname = "P"\nwikidata_id = "Q1"\n',
                                     encoding="utf-8")
    real = config.load_collections
    monkeypatch.setattr(config, "load_collections", lambda directory=tmp_path: real(tmp_path))
    img = Image(url="https://upload.wikimedia.org/x/A.jpg", kind="commons", width_px=4000, height_px=3000)
    works = {"wd-Q10": Work(id="wd-Q10", artist="P", title_original="One", images=[img], status=Status.AUTO_ACCEPTED),
             "wd-Q20": Work(id="wd-Q20", artist="R", title_original="Two", status=Status.AUTO_ACCEPTED)}
    monkeypatch.setattr(catalog, "load", lambda: works)
    monkeypatch.setattr(site.enrich, "load_profiles", lambda: {})
    monkeypatch.setattr(site, "load_place_data", lambda: {"places": []})
    monkeypatch.setattr(site, "TEMPLATE", tmp_path / "tpl")
    (tmp_path / "tpl").mkdir()
    out = site.build(tmp_path / "site")
    assert out["collections"] == ["a", "b"]                      # movements only, in file order
    assert (tmp_path / "site" / "data-a.js").exists() and (tmp_path / "site" / "data-b.js").exists()
    idx = (tmp_path / "site" / "collections.js").read_text(encoding="utf-8")
    assert '"id":"a"' in idx and '"works":1' in idx and "Special:FilePath/A.jpg" in idx


def test_vague_dates_are_not_filed_under_a_year():
    assert site._year(Work(id="a", year="1890s")) == 1890
    assert site._year(Work(id="b", year="c. 1907")) == 1906
    assert site._year(Work(id="c", year="20th century")) is None
    assert site._year(Work(id="d", year=None)) is None


def test_holder_is_the_current_one_not_a_former_collection():
    left = Work(id="a", lender="Städel Museum", history=[
        {"kind": "collection", "label": "Städel Museum", "start": "1912", "end": "1937", "wikidata_id": "Q1"},
        {"kind": "collection", "label": "Kunsthalle Bremen", "start": "1991", "end": None, "wikidata_id": "Q2"}])
    assert site.holder_info(left) == ("Kunsthalle Bremen", "Q2", "Städel Museum (until 1937)")
    gone = Work(id="b", lender="Paul G. Allen Collection", history=[
        {"kind": "collection", "label": "Paul G. Allen Collection", "start": "1998", "end": "2022"}])
    assert site.holder_info(gone) == (None, None, "Paul G. Allen Collection (until 2022)")
    here = Work(id="c", lender="Museu Abelló", history=[{"kind": "collection", "label": "Museu Abelló", "end": None}])
    assert site.holder_info(here) == ("Museu Abelló", None, None)


def test_year_text_prefers_an_inception_within_the_painters_life():
    two = {"P571": _p571("+1800-01-01T00:00:00Z", 7)["P571"] + _p571("+1900-01-01T00:00:00Z", 7)["P571"]}
    assert enrich.year_text(two) == "18th century"                       # no life known: the first value
    assert enrich.year_text(two, (1856, 1920)) == "19th century"         # Riquer: only the 19th century fits
    one = _p571("+1800-01-01T00:00:00Z", 7)
    assert enrich.year_text(one, (1856, 1920)) == "18th century"         # a single value is kept (fact check flags it)


def _entity(labels, aliases=None):
    return {"labels": {l: {"language": l, "value": v} for l, v in labels.items()},
            "aliases": {l: [{"language": l, "value": v} for v in vs] for l, vs in (aliases or {}).items()}}


def test_titles_in_every_language_with_the_collections_language_first():
    e = _entity({"ca": "La nit estelada", "en": "The Starry Night", "fr": "La Nuit étoilée", "ja": "星月夜", "es": "La noche estrellada"},
                {"en": ["Starry Night"], "fr": ["La nuit étoilée"]})
    title, alts = enrich.titles_from_entity(e, ["en", "fr", "nl"])
    assert title == "The Starry Night"
    assert alts[:2] == ["La Nuit étoilée", "La nit estelada"] and "星月夜" in alts and "Starry Night" in alts
    assert alts.count("La Nuit étoilée") == 1          # an alias that repeats a label is not added twice


def test_apply_titles_keeps_titles_from_other_sources():
    e = _entity({"ca": "La nit estelada", "en": "The Starry Night"})
    w = Work(id="wd-Q45585", wikidata_id="Q45585")
    w.set("title_original", "La nit estelada", "wikidata")
    assert enrich.apply_titles(w, e, ["en", "fr"])
    assert w.title_original == "The Starry Night" and "La nit estelada" in w.title_alt
    v = Work(id="wplist-1"); v.set("title_original", "Starry Night (sketch)", "web")
    enrich.apply_titles(v, e, ["en"])
    assert v.title_original == "Starry Night (sketch)" and "The Starry Night" in v.title_alt


def test_alternative_titles_are_exported_for_search():
    w = Work(id="wd-1", artist="Vincent van Gogh", title_original="The Starry Night", title_alt=["La Nuit étoilée"])
    assert site.work_entry(w, {"Vincent van Gogh": 0})["alt"] == ["La Nuit étoilée"]


def test_every_browser_image_is_exported_as_a_version_largest_first_and_capped():
    imgs = [Image(url=f"https://upload.wikimedia.org/wikipedia/commons/a/ab/V{i}.jpg", kind="commons",
                  width_px=1000 + i, height_px=800) for i in range(site.MAX_VERSIONS + 3)]
    eu = Image(url="https://app.coeli.cat/x/portraitMedia", kind="europeana", width_px=5000, height_px=4000)
    museum = Image(url="https://museum/x.jpg", kind="museum", width_px=20000, height_px=20000)
    unsized = Image(url="https://upload.wikimedia.org/wikipedia/commons/c/cd/U.jpg", kind="commons")
    many = Work(id="wd-Q1", artist="Joaquim Mir", images=[museum, unsized, *imgs, eu])
    one = Work(id="wd-Q2", artist="Joaquim Mir", images=[imgs[0]])
    data = site.build_data({w.id: w for w in [many, one]}, {"Joaquim Mir": {}})
    by_id = {e["id"]: e for e in data["works"]}
    versions = by_id["wd-Q1"]["imgs"]
    assert len(versions) == site.MAX_VERSIONS
    assert versions[0] == by_id["wd-Q1"]["img"] and versions[0]["kind"] == "europeana"   # default = largest
    assert [v["w"] for v in versions[1:]] == sorted((v["w"] for v in versions[1:]), reverse=True)
    assert all(v["kind"] != "museum" for v in versions)
    assert "imgs" not in by_id["wd-Q2"] and by_id["wd-Q2"]["img"]


def _profiles():
    return {"Joaquim Mir": {"died": "1940"}, "Joaquim Sunyer": {"died": "1956"}, "Nobody Known": {}}


def test_copyright_hold_by_death_year_note_or_unknown():
    p = _profiles()
    assert site.copyright_hold(Work(id="a", artist="Joaquim Mir"), p, year=2026) is None
    assert site.copyright_hold(Work(id="b", artist="Joaquim Sunyer"), p, year=2026) == {"why": "term", "until": 2036}
    assert site.copyright_hold(Work(id="b", artist="Joaquim Sunyer"), p, year=2037) is None
    assert site.copyright_hold(Work(id="c", artist="Nobody Known"), p, year=2026) == {"why": "unknown"}
    noted = Work(id="d", artist="Joaquim Mir", copyright_note="© VEGAP")
    assert site.copyright_hold(noted, p, year=2026) == {"why": "note", "note": "© VEGAP"}


def test_public_edition_withholds_protected_images_and_internal_notes_private_keeps_all():
    img = Image(url="https://upload.wikimedia.org/x/A.jpg", kind="commons", width_px=4000, height_px=3000,
                author="Some Photographer", license_text="CC BY-SA 4.0")
    free = Work(id="wd-Q1", artist="Joaquim Mir", images=[img], notes=["Fact check: date differs", "a lead"])
    held = Work(id="wd-Q2", artist="Joaquim Sunyer", images=[img])
    works = {w.id: w for w in [free, held]}
    p = _profiles()
    private = {e["id"]: e for e in site.build_data(works, p)["works"]}
    assert "img" in private["wd-Q2"] and "held" not in private["wd-Q2"] and private["wd-Q1"]["notes"] == ["a lead"]
    assert private["wd-Q1"]["img"]["au"] == "Some Photographer"
    data = site.build_data(works, p, public=True)
    public = {e["id"]: e for e in data["works"]}
    assert "img" not in public["wd-Q2"] and public["wd-Q2"]["held"]["why"] == "term"
    assert "img" in public["wd-Q1"] and public["wd-Q1"]["notes"] == [] and "chk" not in public["wd-Q1"]
    assert data["withheld"] == {"Joaquim Sunyer": (1, public["wd-Q2"]["held"]["until"])}
    page = site.credits_page([data])
    assert "Some Photographer" in page and "CC BY-SA 4.0" in page and page.count("<tr>") == 2   # header + one image


def test_europeana_credit_falls_back_to_the_provider_in_via():
    eu = Image(url="https://x/y", kind="europeana", width_px=10, height_px=10, via="europeana (Museu de Montserrat)")
    assert site.image_entry(eu)["credit"] == "Museu de Montserrat"
    assert "credit" not in site.image_entry(Image(url="https://x/z", kind="europeana", via="europeana (size unknown)"))


def test_download_offers_the_original_and_a_jpeg_of_a_tiff():
    jpg = Image(url="https://upload.wikimedia.org/wikipedia/commons/a/a4/Monet_w575.jpg", kind="commons", width_px=1017, height_px=670)
    assert site.download_urls(jpg) == {"o": jpg.url}
    tif = Image(url="https://upload.wikimedia.org/wikipedia/commons/1/1f/Big%20scan.tif", kind="commons", width_px=12000, height_px=9000)
    assert site.download_urls(tif) == {
        "o": tif.url, "dlw": 3840,
        "dl": "https://upload.wikimedia.org/wikipedia/commons/thumb/1/1f/Big%20scan.tif/lossy-page1-3840px-Big%20scan.tif.jpg"}
    eu = Image(url="https://provider.test/image/123", kind="europeana", width_px=800, height_px=600)
    assert site.download_urls(eu) == {"o": eu.url}
    assert site.image_entry(tif)["dl"].endswith(".tif.jpg")


def test_history_of_a_folded_wikidata_item_is_kept(monkeypatch):
    def owner(q):
        return {"mainsnak": {"datavalue": {"value": {"id": q}}}, "qualifiers": {}}
    ents = {"Q21588810": {"claims": {"P127": [owner("Q3103671")]}},
            "Q78833007": {"claims": {"P127": [owner("Q1556283")], "P195": [owner("Q20862230")]}},
            "Q3103671": {"labels": {"en": {"value": "Georges de Bellio"}}},
            "Q1556283": {"labels": {"en": {"value": "Gustav Rau"}}},
            "Q20862230": {"labels": {"en": {"value": "Collection Rau for UNICEF"}}}}
    monkeypatch.setattr(enrich, "_get_entities", lambda http, ids, props: {q: ents[q] for q in ids if q in ents})
    monkeypatch.setattr(enrich, "load_profiles", lambda *a: {})
    w = Work(id="wd-Q21588810", artist="Camille Pissarro", wikidata_id="Q21588810", status=Status.AUTO_ACCEPTED,
             merged_from=["wd-Q78833007"])
    enrich.enrich_works(None, {w.id: w})
    assert {h["label"] for h in w.history} == {"Georges de Bellio", "Gustav Rau", "Collection Rau for UNICEF"}
