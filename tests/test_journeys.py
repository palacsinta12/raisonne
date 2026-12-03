import json

from raisonne import journeys

PLACES = [
    {"id": "barcelona", "name": "Barcelona", "kind": "place", "city": "Barcelona", "lat": 41.4, "lon": 2.17, "aliases": []},
    {"id": "mallorca", "name": "Mallorca", "kind": "place", "city": "Mallorca", "lat": 39.6, "lon": 2.95, "aliases": []},
    {"id": "reus", "name": "Reus", "kind": "place", "city": "Reus", "lat": 41.15, "lon": 1.1, "aliases": [],
     "provenance": {"lat": {"source": "wikidata"}}},
    {"id": "h-abello", "name": "Museu Abelló", "kind": "holder", "city": "Mollet", "lat": 41.54, "lon": 2.21, "aliases": []},
]


def _setup():
    place_list = [{"id": p["id"], "n": p["name"], "k": p["kind"], "c": p["city"], "lat": p["lat"], "lon": p["lon"], "llm": False}
                  for p in PLACES[:2]]
    index = {p["id"]: i for i, p in enumerate(place_list)}
    entries = [
        {"id": "w1", "a": 0, "yr": 1901, "pm": 1, "img": {"tier": "good", "th": "t"}},
        {"id": "w2", "a": 0, "yr": 1903, "pm": 1},
        {"id": "w3", "a": 0, "yr": 1895, "pm": 0, "ph": None},
        {"id": "w4", "a": 1, "yr": 1902, "pm": 1},
    ]
    artists = [{"name": "Joaquim Mir", "places": [{"p": 0, "kind": "born", "start": "1873", "end": "1873"},
                                                   {"p": 0, "kind": "died", "start": "1940", "end": "1940"}]},
               {"name": "Someone Else", "places": []}]
    return place_list, index, entries, artists


def test_guided_journey_resolves_places_filters_and_counts(tmp_path):
    place_list, index, entries, artists = _setup()
    d = tmp_path / "collections" / "c" / "journeys"
    d.mkdir(parents=True)
    (d / "a.json").write_text(json.dumps({"id": "j", "title": "T", "artist": "Joaquim Mir", "stops": [
        {"place": "Barcelona", "text": "{count} here", "works": {"artists": ["Joaquim Mir"], "places": ["Barcelona"]}},
        {"place": "mallorca", "text": "{count} works, {years}", "works": {"artists": ["Joaquim Mir"], "places": ["Mallorca"], "to": 1902}},
        {"place": "Reus", "text": "A place no work uses yet"},
        {"place": "Atlantis", "text": "unknown"}]}), encoding="utf-8")
    out, problems = journeys.build("c", entries, artists, place_list, index, PLACES, root=tmp_path)
    j = next(x for x in out if x["id"] == "j")
    assert [s["w"] for s in j["stops"]] == [["w3"], ["w1"], []]
    assert j["stops"][1]["text"] == "1 works, 1901" and j["src"] == "llm" and j["a"] == 0
    assert place_list[j["stops"][2]["p"]]["n"] == "Reus"           # added to the exported places
    assert problems == ["j stop 4: unknown place 'Atlantis'"]


def test_painter_journey_orders_places_with_birth_first_and_death_last():
    place_list, index, entries, artists = _setup()
    pj = journeys.painter_journey(0, artists[0], entries, place_list)
    assert [(s["title"], s["text"].split(".")[0]) for s in pj["stops"]] == [
        ("Barcelona", "Born here, 1873"), ("Barcelona", "1 work in the catalog painted here, 1895"),
        ("Mallorca", "2 works in the catalog painted here, 1901–1903"), ("Barcelona", "Died here, 1940")]
    assert journeys.painter_journey(1, artists[1], entries, place_list) is None   # too few places


def test_real_guided_journeys_resolve_without_problems():
    from raisonne import catalog, enrich, site
    pd = site.load_place_data()
    data = site.build_data(catalog.load(), enrich.load_profiles(), places=pd["places"], titles=pd.get("titles"),
                           artist_places=pd.get("artists"))
    assert data["problems"] == []
    guided = [j for j in data["journeys"] if j["kind"] == "guided"]
    assert guided and all(j["sources"] and j["src"] == "llm" for j in guided)
