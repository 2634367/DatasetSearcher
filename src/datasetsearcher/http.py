"""One HTTP client for every provider: retries, Retry-After, a per-provider
rate limit, a contact mailto in the User-Agent, an on-disk response cache,
and a stop event that interrupts any wait at once."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
import threading
import time
from pathlib import Path

import requests

from . import __version__

RETRY_STATUS = (429, 500, 502, 503, 504)


class Stopped(Exception):
    """The run was asked to stop while waiting."""


_SECRET = re.compile(r"((?:api_?key|access_token|token|key)=)[^&\s]+", re.I)


def redact(url: str) -> str:
    """URLs go into errors and logs: never with a key in them."""
    return _SECRET.sub(r"\1REDACTED", url or "")


class HTTPError(Exception):
    def __init__(self, status: int, url: str, body: str = ""):
        super().__init__(f"HTTP {status} for {redact(url)}: {body[:200]}")
        self.status = status


class Http:
    def __init__(self, cache_dir: str | Path | None = None, contact: str = "",
                 cache_days: float = 30, retries: int = 8, timeout: float = 90,
                 stop: threading.Event | None = None):
        self.s = requests.Session()
        for scheme in ("https://", "http://"):   # room for every worker thread
            self.s.mount(scheme, requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32))
        ua = f"datasetsearcher/{__version__} (research search tool"
        self.s.headers["User-Agent"] = ua + (f"; mailto:{contact})" if contact else ")")
        self.contact = contact
        self.cache_dir = Path(cache_dir).expanduser() if cache_dir else None
        self.cache_s = cache_days * 86400
        self.retries, self.timeout = retries, timeout
        self.stop = stop or threading.Event()
        self._last: dict[str, float] = {}
        self._pace: dict[str, float] = {}   # learned gap per provider; grows on 429/5xx
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self.counts: Counter = Counter()   # network requests sent, per provider

    # -------- helpers
    def _sleep(self, seconds: float) -> None:
        if self.stop.wait(max(0.0, seconds)):
            raise Stopped()

    def _slower(self, provider: str, floor: float) -> None:
        """A site said slow down: double its gap (at least 0.5 s, at most 10 s)."""
        with self._guard:
            self._pace[provider] = min(10.0, max(0.5, floor, 2 * self._pace.get(provider, 0)))

    def _faster(self, provider: str) -> None:
        """Each success eases the learned gap back toward the site's own minimum."""
        if self._pace.get(provider):
            with self._guard:
                p = self._pace[provider] * 0.97
                self._pace[provider] = p if p > 0.05 else 0.0

    def _throttle(self, provider: str, interval: float) -> None:
        interval = max(interval, self._pace.get(provider, 0.0))
        if interval <= 0:
            return
        with self._guard:
            lock = self._locks.setdefault(provider, threading.Lock())
        with lock:
            wait = self._last.get(provider, 0) + interval - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            self._last[provider] = time.monotonic()

    def _cache_path(self, provider, method, url, params, body) -> Path | None:
        if not self.cache_dir:
            return None
        k = json.dumps([method, url, params, body], sort_keys=True, default=str)
        h = hashlib.sha1(k.encode()).hexdigest()
        return self.cache_dir / provider / h[:2] / f"{h}.json"

    # -------- the one request function
    def request(self, provider: str, url: str, method: str = "GET", *,
                params: dict | None = None, json_body=None, data=None,
                headers: dict | None = None, as_json: bool = True,
                ok404: bool = False, cache: bool = True, min_interval: float = 0.0,
                retry_status: tuple = (), timeout: float | None = None):
        """JSON (or text) of the response. None for 403/404 when ok404.
        Cached responses are returned without touching the network."""
        if self.stop.is_set():
            raise Stopped()
        cpath = self._cache_path(provider, method, url, params, json_body or data) if cache else None
        if cpath and cpath.exists() and time.time() - cpath.stat().st_mtime < self.cache_s:
            try:
                hit = json.loads(cpath.read_text())
                return hit["body"]
            except (ValueError, KeyError):
                pass
        last_err = None
        for i in range(self.retries + 1):
            self._throttle(provider, min_interval)
            with self._guard:
                self.counts[provider] += 1
            try:
                r = self.s.request(method, url, params=params, json=json_body, data=data,
                                   headers=headers, timeout=timeout or self.timeout)
            except requests.exceptions.RequestException as e:
                last_err = e
                self._sleep(min(60, 2 ** i))
                continue
            if ok404 and r.status_code in (403, 404, 410):
                body = None
                break
            if r.status_code in RETRY_STATUS + tuple(retry_status):
                last_err = HTTPError(r.status_code, r.url, r.text)
                self._slower(provider, min_interval)
                ra = r.headers.get("Retry-After", "")
                self._sleep(min(120, float(ra) if ra.replace(".", "", 1).isdigit() else 2 ** i))
                continue
            if r.status_code >= 400:
                raise HTTPError(r.status_code, r.url, r.text)
            body = r.json() if as_json else r.text
            self._faster(provider)
            break
        else:
            raise last_err or HTTPError(0, url)
        if cpath:
            cpath.parent.mkdir(parents=True, exist_ok=True)
            tmp = cpath.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps({"url": redact(url), "body": body}))  # params may hold keys
            tmp.replace(cpath)
        return body
