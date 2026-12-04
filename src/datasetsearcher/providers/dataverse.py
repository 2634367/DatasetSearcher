"""Dataverse datasets (default server: Harvard Dataverse). Offset paging with
start/per_page; the server option points it at any other Dataverse install.
Solr query syntax, so LUCENE."""
from ..records import Page, Record, strip_html
from ..syntax import LUCENE
from .base import Provider, next_offset


class Dataverse(Provider):
    name = "dataverse"
    kind = "datasets"
    syntax = LUCENE.with_(near="~{n}", max_len=400)   # proximity checked live; longer gives 400s
    home = "https://dataverse.harvard.edu"
    options = {"server": "https://dataverse.harvard.edu"}

    def search(self, query, token, cap):
        size = max(1, min(1000, cap))
        params = {"q": query, "type": "dataset", "per_page": size, "start": int(token or 0)}
        j = self.get(self.opts["server"].rstrip("/") + "/api/search", params=params)["data"]
        items = j.get("items", [])
        recs = [Record(self.name, d.get("global_id") or d.get("name", ""), d.get("name", ""),
                       d.get("url", ""),
                       f"{strip_html(d.get('description'))} {' '.join(d.get('keywords') or [])}".strip(),
                       extra={"published": d.get("published_at", ""), "dataverse": d.get("name_of_dataverse", ""),
                              "doi": d.get("global_id", "")})
                for d in items]
        total = j.get("total_count")
        return Page(recs, next_offset(token, len(items), size, total), total)
