"""Record and replay provider responses for tests/test_providers.py.

Record one (needs network):
    .venv/bin/python tests/fixturetools.py <provider> "<query>"
writes tests/fixtures/<provider>.json: the query, the responses the first
search() call received (lists trimmed to 3 items, text to 5000 chars) and what
search() returned. The test replays the responses and checks the same result.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def trim(x):
    if isinstance(x, list):
        return [trim(v) for v in x[:3]]
    if isinstance(x, dict):
        return {k: trim(v) for k, v in x.items()}
    if isinstance(x, str) and len(x) > 5000:
        return x[:5000]
    return x


class ReplayHttp:
    """Stands in for Http: returns the recorded responses in order."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, provider, url, method="GET", **kw):
        self.calls.append((url, kw.get("params"), kw.get("json_body")))
        if not self.responses:
            raise AssertionError(f"unexpected extra request to {url}")
        return self.responses.pop(0)


class RecordHttp:
    def __init__(self, real):
        self.real, self.responses = real, []

    def request(self, provider, url, method="GET", **kw):
        kw["cache"] = False
        body = self.real.request(provider, url, method, **kw)
        self.responses.append(trim(body))
        return body


def fake_keys(cls):
    """Replays never use real keys; a provider that needs one gets a dummy."""
    return {k: "test" for k in cls.keys} if cls.requires_key else {}


def summary(page):
    return {"n": len(page.records), "next_is_none": page.next is None,
            "total": page.total,
            "first": page.records[0].__dict__ if page.records else None}


def record(name, query):
    sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
    from datasetsearcher.config import load_config
    from datasetsearcher.http import Http
    from datasetsearcher.providers import registry
    cfg = load_config(None)
    rec = RecordHttp(Http(contact=cfg.contact))
    cls = registry()[name]
    prov = cls(rec, cfg.keys_for(cls), cfg.provider_options(name), cfg.contact)
    prov.search(query, None, 5)
    # replay the trimmed responses so the expectation matches what the test sees
    page = cls(ReplayHttp(rec.responses), fake_keys(cls)).search(query, None, 5)
    out = {"provider": name, "query": query, "responses": rec.responses, "expect": summary(page)}
    FIXTURES.mkdir(exist_ok=True)
    (FIXTURES / f"{name}.json").write_text(json.dumps(out, indent=1, default=str))
    print(f"wrote {FIXTURES / (name + '.json')}: {summary(page)['n']} records, total {page.total}")


if __name__ == "__main__":
    record(sys.argv[1], sys.argv[2])
