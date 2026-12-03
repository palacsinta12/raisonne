import re
from pathlib import Path

import pytest
import requests

from raisonne import catalog
from raisonne.http import Http, RobotsDisallowed
from raisonne.model import ConfirmationNotAllowed, Image, Status, Work

SRC = Path(__file__).resolve().parents[1] / "src" / "raisonne"


# -- confirmation guard -------------------------------------------------------
def test_set_status_cannot_confirm():
    w = Work(id="bm-1")
    with pytest.raises(ConfirmationNotAllowed):
        w.set_status(Status.CONFIRMED)
    with pytest.raises(ConfirmationNotAllowed):
        w.set_status("confirmed")


def test_only_review_module_assigns_confirmed():
    offenders = []
    for py in SRC.rglob("*.py"):
        if py.name in {"review.py", "model.py"}:
            continue
        if re.search(r"Status\.CONFIRMED|[\"']confirmed[\"']", py.read_text(encoding="utf-8")):
            text = py.read_text(encoding="utf-8")
            if re.search(r"status\s*=\s*(Status\.CONFIRMED|[\"']confirmed[\"'])", text):
                offenders.append(py.name)
    assert offenders == []


def test_confirmed_record_fields_frozen():
    w = Work(id="bm-1", status=Status.CONFIRMED)
    with pytest.raises(ConfirmationNotAllowed):
        w.set("title_original", "x", "wikidata")
    w.set_status(Status.NEEDS_REVIEW)
    assert w.status is Status.CONFIRMED


def test_human_value_not_overwritten():
    w = Work(id="bm-1")
    w.set("title_original", "Human title", "human")
    w.set("title_original", "Bot title", "wikidata")
    assert w.title_original == "Human title"


def test_unknown_source_rejected():
    with pytest.raises(ValueError):
        Work(id="x").set("artist", "A", "guess")


# -- catalog merge --------------------------------------------------------------
def test_merge_preserves_confirmed(tmp_path):
    works = {"bm-1": Work(id="bm-1", title_original="Right", status=Status.CONFIRMED)}
    incoming = Work(id="bm-1", title_original="Wrong",
                    provenance={"title_original": {"source": "wikidata"}},
                    images=[Image(url="https://x/a.jpg", kind="commons")])
    merged = catalog.merge(works, incoming)
    assert merged.title_original == "Right"
    assert merged.status is Status.CONFIRMED
    assert len(merged.images) == 1  # candidates may still be added

    path = tmp_path / "catalog.json"
    catalog.save(works, path)
    again = catalog.load(path)
    assert again["bm-1"].status is Status.CONFIRMED
    assert again["bm-1"].title_original == "Right"


def test_merge_dedupes_by_wikidata_id():
    works = {"bm-4": Work(id="bm-4", wikidata_id="Q1", collections=["barcelona-moderna"])}
    catalog.merge(works, Work(id="wd-Q1", wikidata_id="Q1", collections=["catalan-modernisme"]))
    assert list(works) == ["bm-4"]
    assert works["bm-4"].collections == ["barcelona-moderna", "catalan-modernisme"]


def test_save_refuses_works_csv():
    with pytest.raises(ValueError):
        catalog.save({}, catalog.WORKS_CSV)


def test_license_roundtrip_verbatim(tmp_path):
    lic = "  CC BY-SA 4.0 <i>Museu Nacional</i> — «exact»  "
    works = {"x": Work(id="x", images=[Image(url="u", kind="commons", license_text=lic)])}
    catalog.save(works, tmp_path / "c.json")
    assert catalog.load(tmp_path / "c.json")["x"].images[0].license_text == lic


# -- http -----------------------------------------------------------------------
class FakeResp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


class FakeSession:
    def __init__(self, pages):
        self.pages, self.headers, self.calls = pages, {}, []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        if url in self.pages:
            page = self.pages[url]
            return FakeResp(*page) if isinstance(page, tuple) else FakeResp("", page)
        return FakeResp("", 404)


def test_cache_second_call_no_network(tmp_path):
    s = FakeSession({"https://api.test/x": ('{"a": 1}',)})
    h = Http(cache_dir=tmp_path, session=s, sleep=lambda _: None)
    assert h.get_json("https://api.test/x", {"q": "1"}) == {"a": 1}
    h2 = Http(cache_dir=tmp_path, session=s, sleep=lambda _: None)
    h2.get_text("https://api.test/x", {"q": "1"})
    assert h2.network_calls == 0


def test_rate_limit_sleeps(tmp_path):
    slept = []
    t = [0.0]
    s = FakeSession({"https://a.test/1": ("1",), "https://a.test/2": ("2",)})
    h = Http(cache_dir=tmp_path, session=s, min_interval=1.0,
             sleep=slept.append, clock=lambda: t[0])
    h.get_text("https://a.test/1")
    h.get_text("https://a.test/2")
    assert slept == [1.0]


def test_dropped_connection_is_retried(tmp_path):
    class Flaky(FakeSession):
        def get(self, url, params=None, timeout=None):
            if len(self.calls) < 2:
                self.calls.append(url)
                if len(self.calls) == 2:   # a response that ends prematurely (Wikidata, 2026-12-01)
                    raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")
                raise requests.ConnectionError("Connection aborted")
            return super().get(url, params, timeout)
    slept = []
    h = Http(cache_dir=tmp_path, session=Flaky({"https://a.test/x": ("ok",)}), sleep=slept.append)
    assert h.get_text("https://a.test/x") == "ok"
    assert slept == [5.0, 10.0]


def test_dropped_connection_gives_up_after_retries(tmp_path):
    class Down(FakeSession):
        def get(self, url, params=None, timeout=None):
            self.calls.append(url)
            raise requests.ConnectionError("Connection aborted")
    s = Down({})
    h = Http(cache_dir=tmp_path, session=s, retries=2, sleep=lambda _: None)
    with pytest.raises(requests.ConnectionError):
        h.get_text("https://a.test/x")
    assert len(s.calls) == 3


def test_robots_disallowed_never_fetched(tmp_path):
    s = FakeSession({"https://site.test/robots.txt": ("User-agent: *\nDisallow: /private\n",)})
    h = Http(cache_dir=tmp_path, session=s, sleep=lambda _: None)
    with pytest.raises(RobotsDisallowed):
        h.get_text("https://site.test/private/page", check_robots=True)
    assert "https://site.test/private/page" not in s.calls


def test_user_agent_contact_is_the_project_page_by_default(monkeypatch):
    monkeypatch.delenv("RAISONNE_CONTACT", raising=False)
    from raisonne.http import user_agent
    assert "@" not in user_agent()
    assert "github.com/palacsinta12/raisonne" in user_agent()  # the project's page as contact


def test_review_requires_explicit_yes():
    from raisonne.review import confirm as _confirm
    w = Work(id="bm-1")
    assert not _confirm(w, "y")
    assert w.status is Status.NEEDS_REVIEW
    assert _confirm(w, "yes")
    assert w.status is Status.CONFIRMED
    assert w.provenance["status"]["source"] == "human"


def test_robots_403_means_site_off_limits(tmp_path):
    s = FakeSession({"https://museum.test/robots.txt": 403})
    h = Http(cache_dir=tmp_path, session=s, sleep=lambda _: None)
    with pytest.raises(RobotsDisallowed):
        h.get_text("https://museum.test/collection/1", check_robots=True)
    assert s.calls == ["https://museum.test/robots.txt"]


def test_robots_404_means_allowed(tmp_path):
    s = FakeSession({"https://open.test/page": ("ok",)})
    h = Http(cache_dir=tmp_path, session=s, sleep=lambda _: None)
    assert h.get_text("https://open.test/page", check_robots=True) == "ok"


# -- collections config -------------------------------------------------------------
def test_collections_config_and_artist_homes(tmp_path):
    from raisonne import config
    (tmp_path / "movement-a.toml").write_text(
        'id = "movement-a"\nkind = "movement"\nname = "A"\n'
        '[[artists]]\nname = "P"\nwikidata_id = "Q1"\ncommons_category = "Works by P"\ndiscover = true\n'
        '[[artists]]\nname = "Q"\nwikidata_id = "Q2"\n', encoding="utf-8")
    (tmp_path / "show-b.toml").write_text(
        'id = "show-b"\nkind = "exhibition"\nname = "B"\nseed_csv = "b.csv"\n'
        '[[artists]]\nname = "Q"\nwikidata_id = "Q2"\n[[artists]]\nname = "R"\nwikidata_id = "Q3"\n', encoding="utf-8")
    cols = config.load_collections(tmp_path)
    assert [c.id for c in cols] == ["movement-a", "show-b"] and cols[1].seed_csv == "b.csv"
    a = config.artists(tmp_path)
    assert a["P"]["discover"] and a["P"]["home"] == "movement-a" and a["P"]["commons_category"] == "Works by P"
    assert a["Q"]["home"] == "movement-a" and a["Q"]["collections"] == ["movement-a", "show-b"]
    assert a["R"]["home"] == "show-b" and not a["R"]["discover"]


def test_collection_file_must_be_consistent(tmp_path):
    import pytest
    from raisonne import config
    (tmp_path / "x.toml").write_text('id = "y"\nkind = "movement"\nname = "X"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        config.load_collections(tmp_path)


def test_repository_collections_load():
    from raisonne import config
    ids = {c.id for c in config.load_collections()}
    assert {"catalan-modernisme", "barcelona-moderna"} <= ids
    assert config.home("Joaquim Mir") == "catalan-modernisme"
    assert config.home("Pablo Picasso") == "barcelona-moderna"


def test_update_runs_steps_in_order(monkeypatch):
    import raisonne.__main__ as cli
    from raisonne import config
    calls = []
    for name in ("cmd_seed", "cmd_apply_findings", "cmd_match", "cmd_images", "cmd_enrich", "cmd_gaps", "cmd_places", "cmd_check", "cmd_commons_data", "cmd_contribute", "cmd_site"):
        monkeypatch.setattr(cli, name, lambda http, n=name: calls.append(n))
    monkeypatch.setattr(cli, "cmd_discover", lambda http, artist: calls.append(f"discover {artist}"))
    monkeypatch.setattr(config, "artists", lambda: {"P": {"discover": True}, "Q": {"discover": False}})
    cli.cmd_update(None, skip=["site"])
    assert calls == ["cmd_seed", "discover P", "cmd_apply_findings", "cmd_match", "cmd_images", "cmd_commons_data",
                     "cmd_enrich", "cmd_places", "cmd_check", "cmd_contribute", "cmd_gaps"]
    calls.clear()
    cli.cmd_update(None, skip=["site"], start="places")  # resuming a stopped run
    assert calls == ["cmd_places", "cmd_check", "cmd_contribute", "cmd_gaps"]


def test_catalog_split_by_artist_round_trip(tmp_path):
    folder = tmp_path / "catalog"
    works = {
        "a": Work(id="a", artist="Émile Bernard"),
        "b": Work(id="b", artist="Joaquim Mir", status=Status.CONFIRMED),
        "c": Work(id="c", artist=None),
    }
    catalog.save(works, folder)
    assert sorted(p.name for p in folder.glob("*.json")) == ["_unknown.json", "emile-bernard.json", "joaquim-mir.json"]
    again = catalog.load(folder)
    assert set(again) == {"a", "b", "c"}
    assert again["b"].status is Status.CONFIRMED

    # Unchanged files are not rewritten; a file whose artist has no records left is removed.
    mir = folder / "joaquim-mir.json"
    stamp = mir.stat().st_mtime_ns
    del again["a"]
    catalog.save(again, folder)
    assert mir.stat().st_mtime_ns == stamp
    assert not (folder / "emile-bernard.json").exists()
    assert set(catalog.load(folder)) == {"b", "c"}
