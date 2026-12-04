"""Dryad datasets. Page-number paging, 100 a page, about 30 anonymous
requests a minute (min_interval 2 s). PHRASE syntax: tested live, the q
parameter does quote phrases ("inner speech" matches the exact phrase) but
treats OR as a literal term (`"a" OR "b"` returns 0 hits even when each
phrase alone has hits), so each spelling is its own query."""
from ..records import Page, Record, strip_html
from ..syntax import PHRASE
from .base import Provider, next_page

API = "https://datadryad.org/api/v2/search"
SIZE = 100


class Dryad(Provider):
    name = "dryad"
    kind = "datasets"
    syntax = PHRASE
    min_interval = 2.0
    home = "https://datadryad.org"

    def search(self, query, token, cap):
        j = self.get(API, params={"q": query, "per_page": SIZE, "page": int(token or 1)})
        batch = j.get("_embedded", {}).get("stash:datasets", [])
        recs = []
        for d in batch:
            doi = (d.get("identifier") or "").replace("doi:", "")
            recs.append(Record(
                self.name, doi or str(d.get("id", "")), d.get("title", ""),
                f"https://doi.org/{doi}" if doi else "",
                f"{strip_html(d.get('abstract'))} {' '.join(d.get('keywords') or [])}".strip(),
                extra={"doi": doi, "published": d.get("publicationDate", ""),
                       "authors": len(d.get("authors") or [])}))
        total = j.get("total")
        return Page(recs, next_page(token, len(batch), SIZE, total), total)
