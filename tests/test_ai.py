from raisonne.ai import jobs
from raisonne.model import Image, Status, Work


def _img(name, w=4000, h=3000, kind="commons"):
    url = f"https://upload.wikimedia.org/wikipedia/commons/a/ab/{name}" if kind == "commons" else name
    return Image(url=url, kind=kind, width_px=w, height_px=h)


def test_image_url_uses_standard_commons_thumbnails():
    assert jobs.image_url(Work(id="x", images=[_img("Big.jpg")])) == \
        "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Big.jpg/960px-Big.jpg"
    assert jobs.image_url(Work(id="x", images=[_img("Scan.tif")])).endswith("/960px-Scan.tif.jpg")
    assert jobs.image_url(Work(id="x", images=[_img("Small.jpg", 600, 400)])).endswith("/a/ab/Small.jpg")
    assert jobs.image_url(Work(id="x", images=[_img("https://app.coeli.cat/x", kind="europeana")])) == "https://app.coeli.cat/x"
    assert jobs.image_url(Work(id="x")) is None


def test_candidates_same_artist_by_title_holder_year():
    rec = Work(id="commons-1", artist="Joaquim Mir", status=Status.NEEDS_REVIEW,
               notes=["Commons file 'La joia, Joaquim Mir.jpg': MNAC"])
    works = {w.id: w for w in [
        rec,
        Work(id="wd-Q1", artist="Joaquim Mir", title_original="La joia", year="1910"),
        Work(id="wd-Q2", artist="Joaquim Mir", title_original="Cel de trons"),
        Work(id="wd-Q3", artist="Ramon Casas", title_original="La joia"),
        Work(id="commons-2", artist="Joaquim Mir", title_original="La joia", status=Status.NEEDS_REVIEW),
    ]}
    assert [c.id for c in jobs.candidates(rec, works)] == ["wd-Q1"]


def test_eval_masks_the_fields_claude_filled_in():
    w = Work(id="commons-5", artist="Joaquim Mir", title_original="Riflessi", year="1901",
             provenance={"title_original": {"source": "llm"}})
    p = jobs.triage_params(w, {"commons-5": w}, masked={"title_original"})
    text = p["messages"][0]["content"][-1]["text"]
    assert "Riflessi" not in text and "1901" in text
    assert p["output_config"]["format"]["schema"]["required"][0] == "decision"


def test_answers_become_flagged_llm_suggestions():
    same = jobs.triage_finding("commons-1", {"decision": "same_as", "same_as_id": "wd-Q1", "confidence": "high",
                                             "reason": "same file", "title": None, "year": None, "holder": None,
                                             "medium": None}, "https://c/f", "2026-11-15")
    assert same["source"] == "llm" and same["suggest"] == {"kind": "same_as", "record": "wd-Q1",
                                                          "reason": "[AI triage, high confidence] same file"}
    keep = jobs.triage_finding("commons-2", {"decision": "keep", "same_as_id": None, "confidence": "medium",
                                             "reason": "new", "title": "Maspujols", "year": "1910", "holder": None,
                                             "medium": None}, "u", "d")
    assert keep["suggest"]["set"] == {"title_original": "Maspujols", "year": "1910"}
    desc = jobs.describe_finding("wd-Q1", {"description": " A sunlit village. ", "visible": []}, "u", "d")
    assert desc["set"] == {"description": "A sunlit village."}


def test_estimate_uses_batch_prices():
    p = {"system": "x" * 3200, "messages": [{"content": [{"type": "text", "text": ""}, {"type": "image"}]}]}
    est = jobs.estimate([p], "claude-opus-5-5")
    assert est["input_tokens"] == 1000 + jobs.EST_IMAGE_TOKENS
    expected = ((1000 + jobs.EST_IMAGE_TOKENS) * 4 + jobs.EST_OUTPUT_TOKENS * 20) / 1e6 * 0.5
    assert est["usd"] == round(expected, 3)


def test_inline_images_replaces_urls_in_memory_and_marks_missing():
    from raisonne.ai import batch

    class Resp:
        def __init__(self, ok):
            self.status_code = 200 if ok else 404
            self.headers = {"content-type": "image/jpeg"}
            self.content = b"\xff\xd8jpeg"

    class Session:
        def get(self, url, timeout):
            return Resp("good" in url)

    params = {"messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "url", "url": "https://x/good.jpg"}},
        {"type": "image", "source": {"type": "url", "url": "https://y/bad.jpg"}},
        {"type": "text", "text": "facts"}]}]}
    out, missing = batch.inline_images(params, Session(), {})
    blocks = out["messages"][0]["content"]
    assert blocks[0]["source"]["type"] == "base64" and blocks[0]["source"]["media_type"] == "image/jpeg"
    assert blocks[1] == {"type": "text", "text": "(this image could not be loaded)"} and missing == 1
    assert params["messages"][0]["content"][0]["source"]["type"] == "url"  # the saved request keeps the link
