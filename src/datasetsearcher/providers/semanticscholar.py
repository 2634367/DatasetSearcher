"""Semantic Scholar papers (bulk search). Token paging. Its query language:
"quoted phrase", + (and), | (or), - (not), word* prefix. Terms are ANDed by
default, so variants are joined with " | ". Anonymous access is throttled
hard, so requests are spaced out and 429 is retried."""
from ..records import Page, Record
from ..syntax import LUCENE
from .base import Provider

API = "https://api.semanticscholar.org/graph/v1/paper/search/bulk"
FIELDS = "title,abstract,externalIds,year,openAccessPdf,url,isOpenAccess"


class SemanticScholar(Provider):
    name = "semanticscholar"
    kind = "papers"
    syntax = LUCENE.with_(or_joiner=" | ", wildcard="*")
    keys = ("semanticscholar",)
    home = "https://www.semanticscholar.org"
    min_interval = 1.1
    retry_status = (429,)
    options = {"filter": ""}            # extra params as "year=2015-,fieldsOfStudy=Medicine"

    def headers(self):
        return {"x-api-key": self.key} if self.key else {}

    def search(self, query, token, cap):
        params = {"query": query, "fields": FIELDS}
        for kv in filter(None, self.opts["filter"].split(",")):
            k, _, v = kv.partition("=")
            params[k.strip()] = v.strip()
        if token:
            params["token"] = token
        j = self.get(API, params=params)
        data = j.get("data", [])
        return Page([self.to_record(p) for p in data], j.get("token") if data else None, j.get("total"))

    def to_record(self, p: dict) -> Record:
        ids = p.get("externalIds") or {}
        return Record(
            self.name, p["paperId"], p.get("title") or "",
            p.get("url") or f"https://www.semanticscholar.org/paper/{p['paperId']}",
            p.get("abstract") or "", kind="paper",
            extra={"doi": ids.get("DOI", ""), "pmid": ids.get("PubMed", ""),
                   "pmcid": ids.get("PubMedCentral", ""), "arxiv": ids.get("ArXiv", ""),
                   "year": p.get("year"),
                   "open_access": bool(p.get("isOpenAccess") or p.get("openAccessPdf"))})
