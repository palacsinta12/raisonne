"""Run AI jobs through the Message Batches API: dry run, submit, status, collect."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .. import catalog
from ..discover.europeana import ENV_PATH
from . import jobs

AI_DIR = catalog.ROOT / "data" / "ai"
LOG = AI_DIR / "batches.json"


def api_key() -> str | None:
    """ANTHROPIC_API_KEY from the environment or the git-ignored .env file."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "ANTHROPIC_API_KEY":
                return v.strip().strip('"') or None
    return None


def client():
    import anthropic
    key = api_key()
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _log() -> list[dict]:
    return json.loads(LOG.read_text(encoding="utf-8"))["batches"] if LOG.exists() else []


def _save_log(entries: list[dict]) -> None:
    AI_DIR.mkdir(parents=True, exist_ok=True)
    LOG.write_text(json.dumps({"batches": entries}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build(job: str, pilot: int | None, model: str, images: bool, evaluate: bool) -> tuple[list[dict], dict]:
    """(requests as [{custom_id, params, expected?}], works) for a job."""
    works = catalog.load()
    reqs = []
    if job == "triage":
        if evaluate:
            for w, expected in jobs.eval_pool(works):
                masked = {k for k, p in w.provenance.items() if p.get("source") == "llm"}
                reqs.append({"custom_id": w.id, "expected": expected,
                             "params": jobs.triage_params(w, works, model, images, masked)})
        for w in jobs.triage_pool(works):
            reqs.append({"custom_id": w.id, "params": jobs.triage_params(w, works, model, images)})
    elif job == "describe":
        for w in jobs.describe_pool(works):
            p = jobs.describe_params(w, model)
            if p:
                reqs.append({"custom_id": w.id, "params": p})
    else:
        raise ValueError(job)
    if pilot:
        expected = [r for r in reqs if "expected" in r][: pilot // 2]
        reqs = expected + [r for r in reqs if "expected" not in r][: pilot - len(expected)]
    return reqs, works


def count_exact(reqs: list[dict], sample: int = 3) -> list[int] | None:
    """Exact input tokens for a few requests via count_tokens (free), scaled to all. None without a key."""
    if not api_key():
        return None
    try:
        c = client()
        counts = []
        for r in reqs[:sample]:
            p = r["params"]
            # count_tokens rejects URL images: count the text exactly, add a fixed allowance per image
            content = p["messages"][0]["content"]
            text_only = [b for b in content if b["type"] != "image"]
            images = len(content) - len(text_only)
            n = c.messages.count_tokens(model=p["model"], system=p["system"],
                                        messages=[{"role": "user", "content": text_only}]).input_tokens
            counts.append(n + images * jobs.EST_IMAGE_TOKENS)
    except Exception as e:  # noqa: BLE001 - fall back to the estimate, but say why
        print(f"count_tokens unavailable ({type(e).__name__}); using a character estimate")
        return None
    avg = sum(counts) / len(counts)
    return [int(avg)] * len(reqs)


def dry_run(job: str, pilot: int | None, model: str, images: bool, evaluate: bool) -> tuple[Path, list[dict], dict]:
    reqs, _ = build(job, pilot, model, images, evaluate)
    AI_DIR.mkdir(parents=True, exist_ok=True)
    path = AI_DIR / f"requests_{job}_{_now()}.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for r in reqs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    exact = count_exact(reqs)
    est = jobs.estimate([r["params"] for r in reqs], model, exact)
    est["token_count"] = ("text exact via count_tokens (3 sampled), images estimated" if exact
                          else "estimated from characters")
    return path, reqs, est


IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
MAX_IMAGE_BYTES = 4_500_000


def fetch_image(session, url: str, wait: dict) -> tuple[str, str] | None:
    """(media_type, base64) of an image, kept in memory only (never written to disk or the cache)."""
    import base64
    import time
    from urllib.parse import urlsplit
    host = urlsplit(url).netloc
    delay = 1.0 - (time.monotonic() - wait.get(host, 0.0))
    if delay > 0:
        time.sleep(delay)  # polite: one request per second per host
    wait[host] = time.monotonic()
    try:
        r = session.get(url, timeout=60)
    except Exception:  # noqa: BLE001
        return None
    ctype = r.headers.get("content-type", "").split(";")[0].strip()
    if r.status_code != 200 or ctype not in IMAGE_TYPES or len(r.content) > MAX_IMAGE_BYTES:
        return None
    return ctype, base64.standard_b64encode(r.content).decode("ascii")


def inline_images(params: dict, session, wait: dict) -> tuple[dict, int]:
    """The API cannot download images from Wikimedia itself, so send them as base64.
    Returns (params with image data, number of images that could not be fetched and were left out)."""
    import copy
    p = copy.deepcopy(params)
    missing = 0
    content = []
    for block in p["messages"][0]["content"]:
        if block["type"] == "image" and block["source"]["type"] == "url":
            got = fetch_image(session, block["source"]["url"], wait)
            if got is None:
                missing += 1
                content.append({"type": "text", "text": "(this image could not be loaded)"})
                continue
            block = {"type": "image", "source": {"type": "base64", "media_type": got[0], "data": got[1]}}
        content.append(block)
    p["messages"][0]["content"] = content
    return p, missing


MAX_UPLOAD_BYTES = 60_000_000  # one batch upload; larger jobs go as several batches (a ~250 MB upload was aborted)


def chunks(prepared: list[tuple[dict, int]], limit: int = MAX_UPLOAD_BYTES) -> list[list[dict]]:
    """Split (request, size in bytes) pairs into consecutive groups of at most `limit` bytes each."""
    out, size = [[]], 0
    for req, n in prepared:
        if out[-1] and size + n > limit:
            out.append([])
            size = 0
        out[-1].append(req)
        size += n
    return [c for c in out if c]


def submit(job: str, path: Path, reqs: list[dict], model: str, est: dict) -> list[str]:
    import requests as http_requests
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    from ..http import user_agent
    session = http_requests.Session()
    session.headers["User-Agent"] = user_agent()
    wait, missing, prepared = {}, 0, []
    for r in reqs:
        params, n = inline_images(r["params"], session, wait)
        missing += n
        req = Request(custom_id=r["custom_id"], params=MessageCreateParamsNonStreaming(**params))
        prepared.append((req, len(json.dumps(req))))
    if missing:
        print(f"  {missing} image(s) could not be fetched and were left out")
    ids = []
    for group in chunks(prepared):
        batch = client().messages.batches.create(requests=group)
        entries = _log()
        entries.append({"id": batch.id, "job": job, "model": model, "created": _now(), "requests_file": path.name,
                        "requests": len(group), "estimate_usd": round(est["usd"] * len(group) / len(reqs), 3),
                        "status": batch.processing_status})
        _save_log(entries)  # logged at once, so a later group's failure does not lose this one
        ids.append(batch.id)
    return ids


def status() -> list[dict]:
    entries = _log()
    if entries and api_key():
        c = client()
        for e in entries:
            if e.get("status") not in ("collected", "failed"):
                b = c.messages.batches.retrieve(e["id"])
                e["status"] = b.processing_status
                e["counts"] = {"succeeded": b.request_counts.succeeded, "errored": b.request_counts.errored,
                               "processing": b.request_counts.processing}
        _save_log(entries)
    return entries


def pending_ids(entries: list[dict]) -> list[str]:
    """Batches that have ended at Anthropic but are not collected yet."""
    return [e["id"] for e in entries if e.get("status") == "ended"]


def collect_pending() -> list[dict]:
    """Refresh the statuses, then collect every ended batch not yet collected (`ai collect *`)."""
    return [collect(i) for i in pending_ids(status())]


def collect(batch_id: str) -> dict:
    """Write the batch's answers as findings; report usage, cost and (for eval records) agreement."""
    entries = _log()
    entry = next(e for e in entries if e["id"] == batch_id)
    reqs = {json.loads(l)["custom_id"]: json.loads(l) for l in (AI_DIR / entry["requests_file"]).read_text(encoding="utf-8").splitlines()}
    works = catalog.load()
    findings, usage, errors, agree, disagree = [], {"input": 0, "output": 0}, [], 0, []
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    c = client()  # keep a reference: a temporary client is garbage-collected and closes the stream mid-read
    for result in c.messages.batches.results(batch_id):
        rid = result.custom_id
        if result.result.type != "succeeded":
            errors.append(f"{rid}: {result.result.type}")
            continue
        msg = result.result.message
        usage["input"] += msg.usage.input_tokens
        usage["output"] += msg.usage.output_tokens
        if msg.stop_reason == "refusal":
            errors.append(f"{rid}: refusal")
            continue
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            answer = json.loads(text)
        except json.JSONDecodeError:
            errors.append(f"{rid}: unparsable answer")
            continue
        w = works.get(rid)
        src = jobs.commons_page(w) if w else "https://commons.wikimedia.org/"
        if entry["job"] == "triage":
            expected = reqs.get(rid, {}).get("expected")
            if expected:  # evaluation record: compare, do not re-apply
                if answer["decision"] == expected:
                    agree += 1
                else:
                    disagree.append(f"{rid}: expected {expected}, got {answer['decision']} ({answer['reason']})")
                continue
            findings.append(jobs.triage_finding(rid, answer, src, day))
        else:
            findings.append(jobs.describe_finding(rid, answer, src, day))
    out = AI_DIR / f"findings_{entry['job']}_{batch_id}.json"
    if findings:
        out.write_text(json.dumps({"_note": f"Claude {entry['model']} via the Message Batches API, batch {batch_id}. "
                                            "Source llm: applied automatically and flagged.", "findings": findings},
                                  ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pin, pout = jobs.PRICES[entry["model"]]
    cost = (usage["input"] * pin + usage["output"] * pout) / 1e6 * jobs.BATCH_DISCOUNT
    entry.update({"status": "collected" if findings or agree or disagree else "failed",
                  "findings_file": out.name if findings else None, "usage": usage, "cost_usd": round(cost, 4),
                  "errors": errors, "eval": {"agree": agree, "disagree": disagree} if agree or disagree else None})
    _save_log(entries)
    return entry
