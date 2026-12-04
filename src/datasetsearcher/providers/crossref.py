"""Crossref works. Cursor paging. The query is bag-of-words ranked search:
no boolean operators, no phrases, no wildcards. So PHRASE with the quotes
removed: one query per variant, each a plain word list (ranked, not filtered,
so the local matcher does the real screening). Abstracts are JATS XML."""
from ..records import Page, Record, strip_html
from ..syntax import PHRASE
from .base import Provider

API = "https://api.crossref.org/works"


class Crossref(Provider):
    name = "crossref"
    kind = "papers"
    syntax = PHRASE.with_(quote="")
    home = "https://www.crossref.org"
    options = {"filter": ""}            # Crossref filter, e.g. "has-abstract:true,from-pub-date:2015"

    def search(self, query, token, cap):
        size = min(1000, max(20, cap))
        params = {"query": query, "rows": size, "cursor": token or "*",
                  "select": "DOI,title,abstract,subject,issued,URL,type,license"}
        if self.opts["filter"]:
            params["filter"] = self.opts["filter"]
        if self.contact:
            params["mailto"] = self.contact
        msg = self.get(API, params=params).get("message", {})
        items = msg.get("items", [])
        nxt = msg.get("next-cursor")
        done = not items or len(items) < size or nxt in (None, token)
        return Page([self.to_record(i) for i in items], None if done else nxt,
                    msg.get("total-results"))

    def to_record(self, i: dict) -> Record:
        year = ((i.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        return Record(
            self.name, i.get("DOI", ""), strip_html((i.get("title") or [""])[0]),
            i.get("URL", ""),
            f"{strip_html(i.get('abstract'))} {' '.join(i.get('subject') or [])}".strip(),
            kind="paper", extra={"doi": i.get("DOI", ""), "year": year, "type": i.get("type", "")})
