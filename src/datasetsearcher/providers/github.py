"""GitHub repository search. Page-number paging; the search API only reaches
the first 1000 results of a query and allows 30 requests a minute."""
from ..records import Page, Record
from ..syntax import LUCENE
from .base import Provider, next_page

API = "https://api.github.com/search/repositories"
SIZE = 100
LIMIT = 1000    # results the search API will ever return for one query


class GitHub(Provider):
    name = "github"
    kind = "code"
    # quoted phrases and OR work; at most 5 AND/OR/NOT operators and 256 characters per query
    syntax = LUCENE.with_(max_or=5, max_len=240, wildcard=None)
    keys = ("github",)
    requires_key = True
    min_interval = 2.1
    retry_status = (403, 429)       # secondary rate limit answers 403
    home = "https://github.com"
    options = {"qualifiers": ""}    # appended to every query, e.g. "in:name,description,readme"

    def headers(self):
        return {"Authorization": f"Bearer {self.key}",
                "Accept": "application/vnd.github+json"}

    def search(self, query, token, cap):
        q = f"{query} {self.opts['qualifiers']}".strip()
        j = self.get(API, params={"q": q, "per_page": SIZE, "page": int(token or 1)})
        items = j.get("items", [])
        total = j.get("total_count")
        recs = []
        for x in items:
            topics = x.get("topics") or []
            recs.append(Record(
                self.name, x["full_name"], x["full_name"], x.get("html_url", ""),
                f"{x.get('description') or ''} {' '.join(topics)}".strip(),
                kind="code",
                extra={"stars": x.get("stargazers_count"), "language": x.get("language"),
                       "updated": x.get("updated_at", ""), "topics": topics}))
        return Page(recs, next_page(token, len(items), SIZE, min(total or 0, LIMIT)), total)
