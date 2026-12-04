"""OpenAlex works. Cursor paging with a key; without one the API refuses
cursors past page 1, so it falls back to page numbers (first 10,000 hits
only). Its search takes quoted phrases and
AND / OR / NOT but rejects wildcards on the default (stemmed) search, so
LUCENE without the trailing *. The default search also reads full text."""
from ..records import Page, Record, strip_html
from ..syntax import LUCENE
from .base import Provider, next_page

API = "https://api.openalex.org/works"


def abstract_text(inv: dict | None) -> str:
    """Rebuild an abstract from OpenAlex's abstract_inverted_index."""
    words = {}
    for w, positions in (inv or {}).items():
        for p in positions:
            words[p] = w
    return " ".join(words[i] for i in sorted(words))


class OpenAlex(Provider):
    name = "openalex"
    kind = "papers"
    syntax = LUCENE.with_(wildcard=None)
    keys = ("openalex",)
    home = "https://openalex.org"
    options = {"filter": ""}            # OpenAlex filter string, e.g. "is_oa:true,from_publication_date:2015-01-01"

    def search(self, query, token, cap):
        size = min(200, max(25, cap))
        params = {"search": query, "per-page": size}
        params.update({"cursor": token or "*"} if self.key else {"page": int(token or 1)})
        if self.opts["filter"]:
            params["filter"] = self.opts["filter"]
        if self.key:
            params["api_key"] = self.key
        if self.contact:
            params["mailto"] = self.contact
        j = self.get(API, params=params)
        res = j.get("results", [])
        meta = j.get("meta", {})
        total = meta.get("count")
        if self.key:
            nxt = meta.get("next_cursor")
            nxt = nxt if res and len(res) >= size and nxt != token else None
        else:
            nxt = next_page(token, len(res), size, min(total or 0, 10000))
        return Page([self.to_record(w) for w in res], nxt, total)

    def to_record(self, w: dict) -> Record:
        ids = w.get("ids") or {}
        doi = (w.get("doi") or "").removeprefix("https://doi.org/")
        pmid = (ids.get("pmid") or "").rsplit("/", 1)[-1]
        pmcid = (ids.get("pmcid") or "").rsplit("/", 1)[-1]
        kw = " ".join(k.get("display_name", "") for k in w.get("keywords") or [])
        oa = w.get("open_access") or {}
        return Record(
            self.name, w["id"].rsplit("/", 1)[-1], strip_html(w.get("display_name") or w.get("title")),
            w.get("doi") or w["id"], f"{abstract_text(w.get('abstract_inverted_index'))} {kw}".strip(),
            kind="paper",
            extra={"doi": doi, "pmid": pmid, "pmcid": pmcid, "year": w.get("publication_year"),
                   "open_access": bool(oa.get("is_oa")), "cited_by": w.get("cited_by_count")})
