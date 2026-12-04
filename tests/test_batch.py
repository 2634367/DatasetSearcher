"""OpenNeuro's batched citing-paper lookup (batch_papers option)."""
import threading

from datasetsearcher.providers.openneuro import OpenNeuro
from datasetsearcher.records import Record

# Which accessions each fake paper's full text mentions.
PAPERS = {
    "PMC1": "data from ds000001 and ds000002",
    "PMC2": "we used ds000001.",
    "PMC3": "openneuro.org/datasets/ds000002/versions/1",
    "PMC4": "ds000001 again",
    "PMC5": "not ds0000012 nor xds000003",
}


class FakeHttp:
    def __init__(self, results):
        self.results, self.calls = results, []
        self.stop = threading.Event()

    def request(self, provider, url, method="GET", **kw):
        self.calls.append(url.rsplit("/", 1)[-1])
        if url.endswith("/search"):
            q = kw["params"]["query"]
            if q.startswith("("):  # combined search
                return {"resultList": {"result": [{"pmcid": p} for p in self.results]}}
            acc = q.split('"')[1]
            return {"resultList": {"result": [{"pmcid": f"SOLO-{acc}"}]}}
        if url.endswith("/fullTextXML"):
            return f"<body>{PAPERS.get(url.split('/')[-2], '')}</body>"
        return ""  # S3: no files


def provider(results, **opts):
    return OpenNeuro(FakeHttp(results), options={"batch_papers": 3, "papers_per_record": 2, **opts})


def recs(*ids):
    return [Record("openneuro", i, i) for i in ids]


def test_batch_assigns_papers_by_mention():
    p = provider(["PMC1", "PMC2", "PMC3", "PMC4", "PMC5"])
    got = p._batch(["ds000001", "ds000002", "ds000003"], 2)
    # all five results seen (fewer than the budget of 12), so every accession is settled
    assert got == {"ds000001": ["PMC1", "PMC2"], "ds000002": ["PMC1", "PMC3"], "ds000003": []}
    assert p.http.calls == ["search"] + ["fullTextXML"] * 5   # ds000003 never fills: every result read


def test_batch_stops_reading_once_every_accession_is_full():
    p = provider(["PMC1", "PMC3", "PMC2", "PMC4"])
    got = p._batch(["ds000001", "ds000002"], 1)
    assert got == {"ds000001": ["PMC1"], "ds000002": ["PMC1"]}
    assert p.http.calls == ["search", "fullTextXML"]


def test_budget_exhausted_leaves_short_accessions_to_their_own_search():
    many = ["PMC2"] * 12   # 12 = budget for 3 accessions x 2 papers x 2
    p = provider(many)
    got = p._batch(["ds000001", "ds000002", "ds000003"], 2)
    assert got == {"ds000001": ["PMC2", "PMC2"]}


def test_prefetch_then_deep_uses_batched_papers():
    p = provider(["PMC1", "PMC2", "PMC3"])
    steps = []
    p.prefetch(recs("ds000001", "ds000002", "ds000003", "ds000009"),
               lambda total: (steps.append(total), steps.append)[1])
    assert steps[0] == 2   # two groups of up to 3
    text = p.deep(Record("openneuro", "ds000001", ""))
    assert "[paper PMC1]" in text and "[paper PMC2]" in text and "SOLO" not in text


def test_off_by_default_searches_each_dataset():
    p = OpenNeuro(FakeHttp(["PMC1"]), options={})
    p.prefetch(recs("ds000001"), lambda total: (_ for _ in ()).throw(AssertionError))
    assert "[paper SOLO-ds000001]" in p.deep(Record("openneuro", "ds000001", ""))


class FailingHttp(FakeHttp):
    """FakeHttp whose full text for some papers, or whose combined search, fails."""

    def __init__(self, results, bad=(), search_fails=False):
        super().__init__(results)
        self.bad, self.search_fails = set(bad), search_fails

    def request(self, provider, url, method="GET", **kw):
        if url.endswith("/fullTextXML") and url.split("/")[-2] in self.bad:
            self.calls.append("fullTextXML")
            raise RuntimeError("HTTP 500")
        if self.search_fails and url.endswith("/search") and kw["params"]["query"].startswith("("):
            self.calls.append("search")
            raise RuntimeError("HTTP 500")
        return super().request(provider, url, method, **kw)


def test_unreadable_paper_is_skipped_and_short_accessions_search_alone():
    p = OpenNeuro(FailingHttp(["PMC1", "PMC5", "PMC2"], bad={"PMC5"}),
                  options={"batch_papers": 3, "papers_per_record": 2})
    got = p._batch(["ds000001", "ds000002", "ds000003"], 2)
    # PMC5 could have mentioned anyone, so only the full accession is settled
    assert got == {"ds000001": ["PMC1", "PMC2"]}


def test_failed_batch_keeps_other_batches_and_falls_back():
    p = OpenNeuro(FailingHttp(["PMC1", "PMC2", "PMC3"], search_fails=True),
                  options={"batch_papers": 2, "papers_per_record": 2})
    steps = []
    p.prefetch(recs("ds000001", "ds000002"), lambda total: (steps.append(total), steps.append)[1])
    assert steps == [1, 1]   # the failed group still advances the bar
    assert "[paper SOLO-ds000001]" in p.deep(Record("openneuro", "ds000001", ""))
