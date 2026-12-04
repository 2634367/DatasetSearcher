"""Stop mid-run, resume, and get the same outputs as an uninterrupted run."""
import csv
import time

import pytest

from datasetsearcher import providers as reg_mod
from datasetsearcher.config import Config
from datasetsearcher.providers.base import Provider
from datasetsearcher.records import Page, Record
from datasetsearcher.runner import Runner
from datasetsearcher.searchfile import parse_search
from datasetsearcher.syntax import LUCENE

STOP_AFTER = {"n": None}
CALLS = {"n": 0}


class Fake(Provider):
    """Three pages of two records per query; can trigger a stop mid-run."""
    name = "fake"
    kind = "datasets"
    syntax = LUCENE.with_(max_or=2)   # one term per query

    def search(self, query, token, cap):
        CALLS["n"] += 1
        if STOP_AFTER["n"] is not None and CALLS["n"] > STOP_AFTER["n"]:
            self.http.stop.set()
        page = int(token or 1)
        recs = [Record("fake", f"{query[:12]}-{page}-{i}", f"title {page}{i}",
                       text="about inner speech" if i == 0 else "nothing") for i in range(2)]
        return Page(recs, str(page + 1) if page < 3 else None, 6)


SEARCH = {"name": "t", "kind": "datasets", "also": ["inner speech", "covert speech", "silent speech"]}


@pytest.fixture(autouse=True)
def fake_registry(monkeypatch):
    monkeypatch.setattr(reg_mod, "_REGISTRY", {"fake": Fake})
    monkeypatch.setattr(reg_mod, "_ERRORS", {"_": ""})  # stop real discovery
    STOP_AFTER["n"], CALLS["n"] = None, 0


def cfg(tmp_path):
    return Config(tmp_path / "config.yaml", {"output_dir": str(tmp_path / "out"),
                                             "cache_dir": str(tmp_path / "cache")})


def run_once(tmp_path, stop_after=None):
    c = cfg(tmp_path)
    s = parse_search(SEARCH)
    STOP_AFTER["n"] = stop_after
    r = Runner.create(c, s, s.plans({"fake": Fake}, c), quiet=True)
    return r, r.run()


def read(folder, name):
    with open(folder / name) as f:
        return list(csv.DictReader(f))


def test_uninterrupted(tmp_path):
    r, status = run_once(tmp_path)
    assert status == "done"
    hits = read(r.folder, "hits.csv")
    assert len(hits) == 3 * 6 and sum(bool(h["matched"]) for h in hits) == 9
    assert all(row["status"] == "done" and row["retrieved"] == "6" for row in read(r.folder, "log.csv"))


def test_stop_then_resume_matches(tmp_path):
    full, _ = run_once(tmp_path / "a")
    CALLS["n"] = 0
    r, status = run_once(tmp_path / "b", stop_after=4)
    assert status == "stopped"
    assert r.state.get("status") == "stopped"
    log = read(r.folder, "log.csv")
    assert any(row["status"] == "todo" for row in log)
    STOP_AFTER["n"] = None
    r2 = Runner(cfg(tmp_path / "b"), r.folder, quiet=True)
    assert r2.run() == "done"
    strip = lambda rows: sorted((h["id"], h["matched"], h["queries"]) for h in rows)
    assert strip(read(r2.folder, "hits.csv")) == strip(read(full.folder, "hits.csv"))
    assert [x["retrieved"] for x in read(r2.folder, "log.csv")] == ["6"] * 3


def test_cap_limits_records(tmp_path):
    c = cfg(tmp_path)
    s = parse_search({**SEARCH, "cap": 3})
    r = Runner.create(c, s, s.plans({"fake": Fake}, c), quiet=True)
    r.run()
    assert [x["retrieved"] for x in read(r.folder, "log.csv")] == ["3"] * 3


class Slow(Fake):
    """Writes a STOP file (as `dsearch stop` does) on its 3rd call."""
    def search(self, query, token, cap):
        if CALLS["n"] == 2:
            RUN["r"].state.request("STOP")
            time.sleep(1.2)  # the watcher checks every 0.5 s
        return super().search(query, token, cap)


RUN = {}


def test_stop_file(tmp_path, monkeypatch):
    monkeypatch.setattr(reg_mod, "_REGISTRY", {"fake": Slow})
    c = cfg(tmp_path)
    s = parse_search(SEARCH)
    r = RUN["r"] = Runner.create(c, s, s.plans({"fake": Slow}, c), quiet=True)
    assert r.run() == "stopped"
    assert not r.state.flag("STOP").exists()


class Deep(Fake):
    def deep(self, record):
        return "events: covert speech block" if record.id.endswith("-1-1") else ""


def test_deep_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(reg_mod, "_REGISTRY", {"fake": Deep})
    c = cfg(tmp_path)
    s = parse_search({**SEARCH, "deep": True})
    r = Runner.create(c, s, s.plans({"fake": Deep}, c), quiet=True)
    assert r.run() == "done"
    hits = read(r.folder, "hits.csv")
    assert sum(h["deep_matched"] == "covert speech" for h in hits) == 3


class Packed(Fake):
    syntax = LUCENE


def test_ored_query_over_the_cap_is_split(tmp_path, monkeypatch):
    monkeypatch.setattr(reg_mod, "_REGISTRY", {"fake": Packed})
    c = cfg(tmp_path)
    s = parse_search({**SEARCH, "cap": 4})
    r = Runner.create(c, s, s.plans({"fake": Packed}, c), quiet=True)
    assert len(r.state.tasks("fake", "search")) == 1          # all three terms in one query
    assert r.run() == "done"
    terms = sorted(x["term"] for x in r.state.tasks("fake", "search"))
    assert terms == ["covert speech", "covert speech; silent speech", "inner speech",
                     "inner speech; covert speech; silent speech", "silent speech"]


class Picky(Fake):
    syntax = LUCENE

    def search(self, query, token, cap):
        if query.count(" OR ") > 3:
            raise ValueError("query too long")
        return super().search(query, token, cap)


def test_refused_ored_query_is_split(tmp_path, monkeypatch):
    monkeypatch.setattr(reg_mod, "_REGISTRY", {"fake": Picky})
    c = cfg(tmp_path)
    s = parse_search(SEARCH)
    r = Runner.create(c, s, s.plans({"fake": Picky}, c), quiet=True)
    assert r.run() == "done"
    ok = sorted(x["term"] for x in r.state.tasks("fake", "search") if x["retrieved"])
    assert ok == ["covert speech; silent speech", "inner speech"]
    assert not r.state.tasks("fake", "search", "failed")
