"""Europe PMC papers (abstracts, and open-access full text in the deep pass).
Cursor paging, Lucene syntax. Other providers reuse fulltext() and
papers_mentioning() (OpenNeuro's deep pass reads papers that cite a dataset)."""
import re

from ..records import REPOSITORY_WORDS, Page, Record, strip_html
from ..syntax import LUCENE
from .base import Provider

API = "https://www.ebi.ac.uk/europepmc/webservices/rest"
# One pace for every Europe PMC request, including those OpenNeuro's deep pass
# makes: Http throttles by the name "europepmc", so all callers share it, and
# slows it further on its own when Europe PMC answers 429/5xx. Europe PMC
# allows 10 requests a second and 500 a minute per IP; 0.12 s keeps under both.
INTERVAL = 0.12


class EuropePMC(Provider):
    name = "europepmc"
    kind = "papers"
    syntax = LUCENE.with_(near="~{n}")   # proximity phrases checked live
    home = "https://europepmc.org"
    min_interval = INTERVAL
    deep_workers = 8
    data_filter = ("(" + " OR ".join(f'"{w}"' for w in REPOSITORY_WORDS) + ")"
                   " AND IN_EPMC:Y AND OPEN_ACCESS:Y")
    options = {"filter": "",            # appended with AND, e.g. "OPEN_ACCESS:Y"
               "result_type": "core"}   # core has abstracts; lite is faster

    def search(self, query, token, cap):
        q = f"({query}) AND ({self.opts['filter']})" if self.opts["filter"] else query
        size = min(1000, max(25, cap))
        params = {"query": q, "format": "json", "resultType": self.opts["result_type"],
                  "pageSize": size, "cursorMark": token or "*"}
        if self.contact:
            params["email"] = self.contact
        j = self.get(f"{API}/search", params=params)
        res = j.get("resultList", {}).get("result", [])
        recs = [self.to_record(p) for p in res]
        nxt = j.get("nextCursorMark")
        done = not res or len(res) < size or nxt in (None, token, "*")
        return Page(recs, None if done else nxt, j.get("hitCount"))

    def to_record(self, p: dict) -> Record:
        rid = p.get("pmcid") or (f"PMID{p['pmid']}" if p.get("pmid") else p.get("id", ""))
        kw = " ".join(k for k in (p.get("keywordList") or {}).get("keyword", []) if k)
        return Record(
            self.name, rid, strip_html(p.get("title")),
            f"https://europepmc.org/article/{p.get('source', 'MED')}/{p.get('id', '')}",
            f"{strip_html(p.get('abstractText'))} {kw}", kind="paper",
            extra={"pmcid": p.get("pmcid") or "", "pmid": p.get("pmid") or "",
                   "doi": p.get("doi") or "", "year": p.get("pubYear") or "",
                   "open_access": p.get("isOpenAccess") == "Y"})

    # -------- deep: open-access full text
    def deep_targets(self, records):
        return [r for r in records if r.extra.get("pmcid")]

    def deep(self, record):
        return fulltext(self, record.extra["pmcid"])


def fulltext(provider: Provider, pmcid: str) -> str:
    """Plain text of an open-access paper ('' if Europe PMC has none)."""
    x = provider.http.request("europepmc", f"{API}/{pmcid}/fullTextXML",
                              as_json=False, ok404=True,
                              min_interval=INTERVAL) or ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x))


def papers_mentioning_any(provider: Provider, phrases: list[str], limit: int) -> list[str]:
    """PMCIDs of up to limit open-access papers whose text contains any of
    phrases, in Europe PMC's relevance order (cursor paging)."""
    q = "(" + " OR ".join(f'"{p}"' for p in phrases) + ") AND OPEN_ACCESS:Y"
    out, cursor = [], "*"
    while len(out) < limit:
        size = min(1000, max(25, limit - len(out)))
        j = provider.http.request("europepmc", f"{API}/search", params={
            "query": q, "format": "json", "resultType": "lite",
            "pageSize": size, "cursorMark": cursor}, min_interval=INTERVAL)
        res = j.get("resultList", {}).get("result", [])
        out += [p["pmcid"] for p in res if p.get("pmcid")]
        nxt = j.get("nextCursorMark")
        if len(res) < size or nxt in (None, cursor):
            break
        cursor = nxt
    return out[:limit]


def papers_mentioning(provider: Provider, phrase: str, n: int) -> list[str]:
    """PMCIDs of up to n open-access papers whose text contains phrase."""
    j = provider.http.request("europepmc", f"{API}/search", params={
        "query": f'"{phrase}" AND OPEN_ACCESS:Y', "format": "json",
        "resultType": "lite", "pageSize": max(1, n)},
        min_interval=INTERVAL)
    return [p["pmcid"] for p in j.get("resultList", {}).get("result", []) if p.get("pmcid")][:n]
