"""Local review app for the owner.

    python -m raisonne.review_server [--port 8765] [--no-browser]

Serves a page on 127.0.0.1 only. Each click is applied with review.apply_decision() and saved
to data/catalog/ immediately. Do not run pipeline commands while it is open (both write
the catalog).
"""
from __future__ import annotations

import argparse
import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from . import catalog
from .images.tiers import best, tier
from .review import DecisionError, apply_decision

PAGE = Path(__file__).with_name("review_page.html")
REQUIRED_HEADER = ("X-Raisonne-Review", "1")
_lock = threading.Lock()


def thumb(url: str, kind: str = "", width: int = 640) -> str:
    if "upload.wikimedia.org" in url:
        return f"https://commons.wikimedia.org/wiki/Special:FilePath/{url.rsplit('/', 1)[-1]}?width={width}"
    if kind == "europeana":
        return f"https://api.europeana.eu/thumbnail/v2/url.json?uri={quote(url, safe='')}&type=IMAGE"
    return url


def commons_file_thumb(filename: str, width: int = 400) -> str:
    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(filename.replace(' ', '_'))}?width={width}"


def display_title(w) -> str:
    title = w.title_de or w.title_original
    if title:
        return title
    file_note = next((n for n in w.notes if n.startswith("Commons file '")), None)
    if file_note:
        return "[no title] " + file_note.split("'")[1]
    return "[no title]"


def summary(w) -> dict:
    b = best(w.images)
    return {
        "id": w.id, "artist": w.artist, "title": display_title(w), "year": w.year,
        "status": w.status.value, "exhibition": bool(w.exhibited_in), "excluded": bool(w.excluded),
        "tier": tier(b) if b else None, "notes": len(w.notes), "candidates": len(w.match_candidates),
        "wikidata_id": w.wikidata_id, "suggestion": (w.suggestion or {}).get("kind"),
        "llm": bool((w.suggestion or {}).get("applied")) or any(p.get("source") == "llm" for p in w.provenance.values()),
    }


def detail(w) -> dict:
    d = w.to_dict()
    d["summary"] = summary(w)
    for img in d["images"]:
        img["thumb"] = thumb(img["url"], img["kind"])
        img["tier"] = tier(next(i for i in w.images if i.url == img["url"]))
    d["images"].sort(key=lambda i: -max(i["width_px"] or 0, i["height_px"] or 0))
    for c in d["match_candidates"]:
        c["thumbs"] = [commons_file_thumb(f) for f in c.get("image_files", [])[:1]]
    return d


class Handler(BaseHTTPRequestHandler):
    server_version = "RaisonneReview/0.1"

    def log_message(self, fmt, *args):  # quieter console
        pass

    def _host_ok(self) -> bool:
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "bad host"})
        if self.path in ("/", "/index.html"):
            return self._send(HTTPStatus.OK, PAGE.read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/works":
            works = catalog.load()
            return self._json(HTTPStatus.OK, [summary(w) for w in works.values()])
        if self.path.startswith("/api/works/"):
            wid = unquote(self.path.removeprefix("/api/works/"))
            w = catalog.load().get(wid)
            if w is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": f"no record {wid}"})
            return self._json(HTTPStatus.OK, detail(w))
        return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok() or self.headers.get(REQUIRED_HEADER[0]) != REQUIRED_HEADER[1]:
            return self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
        if not self.path.startswith("/api/works/"):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        wid = unquote(self.path.removeprefix("/api/works/"))
        try:
            length = int(self.headers.get("Content-Length", "0"))
            decision = json.loads(self.rfile.read(min(length, 65536)) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "bad json"})
        with _lock:
            works = catalog.load()
            w = works.get(wid)
            if w is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": f"no record {wid}"})
            try:
                log = apply_decision(w, decision)
            except DecisionError as e:
                return self._json(HTTPStatus.CONFLICT, {"error": str(e)})
            if decision.get("action") == "accept_suggestion":
                for removed, kept in catalog.consolidate(works):  # same_as: fold into that record
                    log += f" (merged {removed} into {kept})"
                    if removed == wid:
                        w = works[kept]
            catalog.save(works)
        print(log)
        return self._json(HTTPStatus.OK, {"log": log, "work": detail(w)})


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m raisonne.review_server")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Review app on {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
