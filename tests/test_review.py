import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from raisonne import catalog, review_server
from raisonne.model import Status, Work
from raisonne.review import DecisionError, apply_decision


def make():
    return Work(id="bm-1", exhibited_in="barcelona-moderna", collections=["barcelona-moderna"],
                match_candidates=[{"wikidata_id": "Q7"}, {"wikidata_id": "Q8"}])


def test_pick_then_confirm():
    w = make()
    apply_decision(w, {"action": "candidate", "n": 2})
    assert w.wikidata_id == "Q8" and w.status is Status.NEEDS_REVIEW
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "confirm"})  # no explicit 'yes'
    apply_decision(w, {"action": "confirm", "answer": "yes"})
    assert w.status is Status.CONFIRMED and w.provenance["status"]["source"] == "human"
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "candidate", "n": 1})  # frozen after confirm
    apply_decision(w, {"action": "note", "text": "checked at the show"})
    assert w.notes[-1].startswith("owner: checked at the show")


def test_exclude_blocks_confirm_until_included():
    w = make()
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "exclude", "reason": "  "})
    apply_decision(w, {"action": "exclude", "reason": "duplicate of wd-Q8"})
    assert w.excluded == "duplicate of wd-Q8" and w.provenance["excluded"]["source"] == "human"
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "confirm", "answer": "yes"})
    apply_decision(w, {"action": "include"})
    assert w.excluded is None


def test_remove_from_exhibition_and_unknown_action():
    w = make()
    apply_decision(w, {"action": "remove_from_exhibition"})
    assert w.exhibited_in is None and "barcelona-moderna" not in w.collections
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "delete"})


def test_excluded_survives_pipeline_merge():
    w = make()
    apply_decision(w, {"action": "exclude", "reason": "not an artwork"})
    works = {"bm-1": w}
    incoming = Work(id="bm-1", excluded=None)
    catalog.merge(works, incoming)
    assert works["bm-1"].excluded == "not an artwork"


# -- server ------------------------------------------------------------------------
@pytest.fixture
def server(tmp_path, monkeypatch):
    path = tmp_path / "catalog.json"
    catalog.save({"bm-1": make()}, path)
    monkeypatch.setattr(catalog, "load", lambda p=path: ORIG_LOAD(p))
    yield from _serve(path, monkeypatch)


ORIG_LOAD = catalog.load
ORIG_SAVE = catalog.save


def _serve(path, monkeypatch):
    monkeypatch.setattr(catalog, "save", lambda works, p=path: ORIG_SAVE(works, p))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), review_server.Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1], path
    srv.shutdown()


def req(port, method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port)
    h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse()
    return r.status, r.read()


def test_server_lists_and_saves_decision(server):
    port, path = server
    status, body = req(port, "GET", "/api/works")
    assert status == 200 and json.loads(body)[0]["id"] == "bm-1"
    status, body = req(port, "POST", "/api/works/bm-1", {"action": "candidate", "n": 1},
                       {"X-Raisonne-Review": "1", "Content-Type": "application/json"})
    assert status == 200
    assert ORIG_LOAD(path)["bm-1"].wikidata_id == "Q7"


def test_server_rejects_post_without_header_or_bad_host(server):
    port, path = server
    status, _ = req(port, "POST", "/api/works/bm-1", {"action": "no_match"}, {"Content-Type": "application/json"})
    assert status == 403
    status, _ = req(port, "POST", "/api/works/bm-1", {"action": "no_match"},
                    {"X-Raisonne-Review": "1"}, host="evil.example:80")
    assert status == 403
    status, _ = req(port, "GET", "/api/works", host="evil.example")
    assert status == 403
    assert ORIG_LOAD(path)["bm-1"].wikidata_id is None


def test_server_confirm_needs_yes(server):
    port, path = server
    h = {"X-Raisonne-Review": "1", "Content-Type": "application/json"}
    status, body = req(port, "POST", "/api/works/bm-1", {"action": "confirm"}, h)
    assert status == 409
    assert ORIG_LOAD(path)["bm-1"].status is Status.NEEDS_REVIEW


def test_reopen_only_confirmed_with_reason():
    w = make()
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "reopen", "reason": "dup", "answer": "yes"})  # not confirmed
    apply_decision(w, {"action": "confirm", "answer": "yes"})
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "reopen", "reason": "", "answer": "yes"})
    with pytest.raises(DecisionError):
        apply_decision(w, {"action": "reopen", "reason": "dup"})
    apply_decision(w, {"action": "reopen", "reason": "duplicate of wd-Q11930976", "answer": "yes"})
    assert w.status is Status.NEEDS_REVIEW and "reopened" in w.notes[-1]
    apply_decision(w, {"action": "exclude", "reason": "duplicate of wd-Q11930976"})
    assert w.excluded


# -- suggestions (LLM/web) ------------------------------------------------------------
from raisonne import findings as _findings  # noqa: E402


def _suggested(kind, source="web", **extra):
    w = Work(id="commons-1", artist="Joaquim Mir")
    _findings.apply({"commons-1": w}, [{"target": "commons-1", "source": source, "source_url": "https://c/f",
                                        "suggest": {"kind": kind, "reason": "why", **extra}}])
    return w


def test_suggestion_is_stored_not_applied():
    w = _suggested("same_as", wikidata_id="Q5")
    assert w.suggestion["kind"] == "same_as" and w.suggestion["source"] == "web"
    assert w.wikidata_id is None and w.status is Status.NEEDS_REVIEW


def test_accept_same_as_sets_human_match():
    w = _suggested("same_as", wikidata_id="Q5")
    apply_decision(w, {"action": "accept_suggestion"})
    assert w.wikidata_id == "Q5" and w.provenance["wikidata_id"]["source"] == "human"
    assert w.suggestion is None and w.status is not Status.CONFIRMED


def test_accept_keep_fills_fields_and_confirms_reject_only_notes():
    w = _suggested("keep", set={"title_original": "Riflessi", "lender": "Museu de Montserrat", "status": "x"})
    apply_decision(w, {"action": "accept_suggestion"})
    assert w.title_original == "Riflessi" and w.provenance["lender"]["source"] == "human"
    assert w.status is Status.CONFIRMED
    w2 = _suggested("not_a_work")
    apply_decision(w2, {"action": "reject_suggestion"})
    assert w2.suggestion is None and not w2.excluded and any("rejected" in n for n in w2.notes)


def test_accept_not_a_work_excludes():
    w = _suggested("not_a_work")
    apply_decision(w, {"action": "accept_suggestion"})
    assert w.excluded == "why"


def test_unknown_suggestion_kind_rejected():
    with pytest.raises(ValueError):
        _suggested("confirm")


def test_server_accept_same_as_folds_into_wikidata_record(tmp_path, monkeypatch):
    from raisonne.model import Image
    path = tmp_path / "catalog.json"
    wd = Work(id="wd-Q5", wikidata_id="Q5", artist="Joaquim Mir", status=Status.AUTO_ACCEPTED)
    cm = _suggested("same_as", wikidata_id="Q5")
    cm.images.append(Image(url="https://x/photo.jpg", kind="commons"))
    catalog.save({"wd-Q5": wd, "commons-1": cm}, path)
    monkeypatch.setattr(catalog, "load", lambda p=path: ORIG_LOAD(p))
    srv = _serve(path, monkeypatch)
    port, _ = next(srv)
    status, body = req(port, "POST", "/api/works/commons-1", {"action": "accept_suggestion"},
                       {"X-Raisonne-Review": "1", "Content-Type": "application/json"})
    next(srv, None)  # shut the server down
    assert status == 200
    out = json.loads(body)
    assert out["work"]["id"] == "wd-Q5" and "merged commons-1 into wd-Q5" in out["log"]
    saved = ORIG_LOAD(path)
    assert list(saved) == ["wd-Q5"] and saved["wd-Q5"].images[0].url == "https://x/photo.jpg"


def test_llm_suggestions_are_applied_automatically_flagged_never_confirmed():
    w = _suggested("keep", source="llm", set={"title_original": "Riflessi", "lender": "Museu de Montserrat"})
    assert w.title_original == "Riflessi" and w.provenance["title_original"]["source"] == "llm"
    assert w.status is Status.AUTO_ACCEPTED and w.suggestion["applied"] == "auto"
    w2 = _suggested("same_as", source="llm", wikidata_id="Q5")
    assert w2.wikidata_id == "Q5" and w2.provenance["wikidata_id"]["source"] == "llm"
    w3 = _suggested("not_a_work", source="llm")
    assert w3.excluded == "why" and w3.status is not Status.CONFIRMED


def test_undo_auto_applied_suggestion_reverts_and_sends_to_review():
    w = _suggested("not_a_work", source="llm")
    apply_decision(w, {"action": "reject_suggestion"})
    assert w.excluded is None and w.status is Status.NEEDS_REVIEW and w.suggestion is None
    w2 = _suggested("same_as", source="llm", wikidata_id="Q5")
    apply_decision(w2, {"action": "reject_suggestion"})
    assert w2.wikidata_id is None
    with pytest.raises(DecisionError):
        apply_decision(_suggested("keep", source="llm"), {"action": "accept_suggestion"})  # already applied


def test_pipeline_does_not_undo_an_accepted_standalone_record():
    from raisonne.match import match_work
    w = _suggested("keep", source="llm", set={"title_original": "Maspujols", "year": "1910"})
    match_work(w, [])  # no Wikidata item: expected for a work of its own
    assert w.status is Status.AUTO_ACCEPTED
    works = {"commons-1": w}
    catalog.merge(works, Work(id="commons-1", artist="Joaquim Mir"))  # rediscovery (needs_review)
    assert w.status is Status.AUTO_ACCEPTED
