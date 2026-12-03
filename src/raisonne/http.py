"""Polite HTTP client: descriptive User-Agent, per-host rate limit, disk cache, robots.txt."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode, urlsplit
from urllib.robotparser import RobotFileParser

import requests

DEFAULT_CACHE = Path(__file__).resolve().parents[2] / ".cache"
RETRY_STATUSES = {429, 500, 502, 503, 504}
BASE_UA = "Raisonne/0.1 (link-only art catalog research project; python-requests)"
PROJECT_URL = "https://github.com/palacsinta12/raisonne"


def user_agent() -> str:
    """User-Agent string with a contact: the project's page, or RAISONNE_CONTACT (URL or email) if set
    (Wikimedia's policy asks for one)."""
    return f"{BASE_UA[:-1]}; {os.environ.get('RAISONNE_CONTACT') or PROJECT_URL})"


class RobotsDisallowed(Exception):
    pass


class Http:
    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE,
        min_interval: float = 1.0,
        retries: int = 3,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.cache_dir = Path(cache_dir)
        self.min_interval = min_interval
        self.retries = retries
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = user_agent()
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}
        self.network_calls = 0
        self.secrets: set[str] = set()  # replaced with [redacted] before anything is cached

    def add_secret(self, value: str) -> None:
        if value:
            self.secrets.add(value)

    # -- public -------------------------------------------------------------
    def get_text(self, url: str, params: dict | None = None, check_robots: bool = False) -> str:
        full = url + ("?" + urlencode(sorted(params.items())) if params else "")
        path = self._cache_path(full)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["body"]
        if check_robots and not self._allowed(full):
            raise RobotsDisallowed(full)
        body = self._fetch(url, params)
        for secret in self.secrets:
            body = body.replace(secret, "[redacted]")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"url": full, "body": body}, ensure_ascii=False), encoding="utf-8")
        return body

    def get_json(self, url: str, params: dict | None = None, check_robots: bool = False):
        return json.loads(self.get_text(url, params, check_robots))

    # -- internals ----------------------------------------------------------
    def _cache_path(self, full_url: str) -> Path:
        h = hashlib.sha256(full_url.encode("utf-8")).hexdigest()
        return self.cache_dir / "http" / h[:2] / f"{h}.json"

    def _fetch(self, url: str, params: dict | None) -> str:
        host = urlsplit(url).netloc
        last = self._last.get(host)
        if last is not None:
            wait = self.min_interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        for attempt in range(self.retries + 1):
            self.network_calls += 1
            try:
                resp = self.session.get(url, params=params, timeout=60)
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError):
                # a dropped or timed-out connection (unattended runs hit this on Commons): wait and retry
                self._last[host] = self._clock()
                if attempt >= self.retries:
                    raise
                self._sleep(5.0 * 2 ** attempt)
                continue
            self._last[host] = self._clock()
            if resp.status_code in RETRY_STATUSES and attempt < self.retries:
                retry_after = getattr(resp, "headers", {}).get("Retry-After", "")
                self._sleep(float(retry_after) if retry_after.isdigit() else 5.0 * 2 ** attempt)
                continue
            resp.raise_for_status()
            return resp.text
        raise AssertionError("unreachable")

    def _allowed(self, full_url: str) -> bool:
        parts = urlsplit(full_url)
        root = f"{parts.scheme}://{parts.netloc}"
        rp = self._robots.get(root)
        if rp is None:
            rp = RobotFileParser()
            try:
                rp.parse(self.get_text(root + "/robots.txt").splitlines())
            except requests.HTTPError as e:
                status = getattr(e.response, "status_code", None)
                if status in (401, 403):
                    rp.disallow_all = True  # access to robots.txt refused: treat site as off-limits
                else:
                    rp.parse([])  # no robots.txt (404 etc.): everything allowed
            self._robots[root] = rp
        return rp.can_fetch(self.session.headers["User-Agent"], full_url)
