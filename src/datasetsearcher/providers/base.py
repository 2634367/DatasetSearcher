"""The provider contract. A provider file is a subclass of Provider that sets a
few class attributes and implements search() (one page per call); the runner
does paging, caps, retries, progress, stop and resume.

    class Zenodo(Provider):
        name = "zenodo"
        kind = "datasets"
        syntax = LUCENE
        keys = ("zenodo",)              # optional keys it can use
        def search(self, query, token, cap) -> Page: ...

Optional:
    mode = "enumerate"      search() lists the whole archive (query ignored);
                            the local matcher keeps what matches
    deep(record) -> str     extra text read for one record (files, full text)
    deep_targets(records)   which records deep() should read (default all)
    prefetch(records, progress)  batch work shared by many deep() calls, done
                            once before them; progress(total) returns a step()
                            that advances a progress bar
    options = {...}         provider-specific options with defaults, settable
                            in config.yaml (providers.<name>) or a search file
"""
from __future__ import annotations

from typing import Iterable

from ..http import Http
from ..records import Page, Record
from ..syntax import LUCENE, Syntax


class Provider:
    name: str = ""
    kind: str = "datasets"          # datasets | papers | code
    mode: str = "query"             # query | enumerate
    syntax: Syntax = LUCENE
    keys: tuple[str, ...] = ()      # key names in config.yaml it can use
    requires_key: bool = False      # True: skipped without one
    min_interval: float = 0.0       # seconds between requests
    retry_status: tuple[int, ...] = ()
    deep_workers: int = 4
    home: str = ""                  # human URL, shown by `dsearch providers`
    # Paper indexes that can search full text: the `filter` option that keeps
    # papers linking a data repository. Set, the provider also joins dataset
    # searches, which then find datasets through the papers that cite them.
    data_filter: str = ""
    options: dict = {}

    def __init__(self, http: Http, keys: dict[str, str] | None = None,
                 options: dict | None = None, contact: str = ""):
        self.http = http
        self.key_values = {k: v for k, v in (keys or {}).items() if v}
        unknown = set(options or {}) - set(self.options) - {"min_interval", "enabled"}
        if unknown:
            raise ValueError(f"{self.name}: unknown option(s) {sorted(unknown)}; "
                             f"known: {sorted(self.options)}")
        self.opts = {**self.options, **(options or {})}
        self.min_interval = float(self.opts.pop("min_interval", self.min_interval))
        self.opts.pop("enabled", None)
        self.contact = contact

    # -------- for subclasses
    @property
    def key(self) -> str:
        """The first configured key this provider can use ('' if none)."""
        return next((self.key_values[k] for k in self.keys if k in self.key_values), "")

    def headers(self) -> dict:
        """Auth headers for every request. Override when a key is sent."""
        return {}

    def get(self, url: str, method: str = "GET", **kw):
        h = {**self.headers(), **kw.pop("headers", {})}
        return self.http.request(self.name, url, method, headers=h or None,
                                 min_interval=self.min_interval,
                                 retry_status=self.retry_status, **kw)

    # -------- the contract
    def search(self, query: str, token: str | None, cap: int) -> Page:
        raise NotImplementedError

    def deep(self, record: Record) -> str:
        raise NotImplementedError

    def deep_targets(self, records: Iterable[Record]) -> list[Record]:
        return list(records)

    def prefetch(self, records: list[Record], progress) -> None:
        """Optional batch work before deep() runs on records."""

    @classmethod
    def has_deep(cls) -> bool:
        return cls.deep is not Provider.deep

    def check(self) -> str:
        """A one-page search that proves the provider answers."""
        page = self.search("brain", None, 1)
        n = page.total if page.total is not None else len(page.records)
        if self.mode == "enumerate":
            return f"ok ({n} records to list)"
        return f"ok ({n} hits for 'brain')"


def next_page(token: str | None, got: int, size: int, total: int | None = None) -> str | None:
    """Page-number paging: the next page number, or None after the last one."""
    page = int(token or 1)
    if got < size or (total is not None and page * size >= total):
        return None
    return str(page + 1)


def next_offset(token: str | None, got: int, size: int, total: int | None = None) -> str | None:
    """Offset paging: the next start offset, or None after the last one."""
    start = int(token or 0) + got
    if got < size or (total is not None and start >= total):
        return None
    return str(start)
