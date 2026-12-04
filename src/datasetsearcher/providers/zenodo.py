"""Zenodo records (latest version of each). Page-number paging, Lucene syntax."""
from ..records import Page, Record, strip_html
from ..syntax import LUCENE
from .base import Provider, next_page

API = "https://zenodo.org/api/records"


class Zenodo(Provider):
    name = "zenodo"
    kind = "datasets"
    syntax = LUCENE.with_(near="~{n}", max_or=10)   # proximity checked live; long ORs give 500s
    keys = ("zenodo",)
    home = "https://zenodo.org"
    options = {"type": "dataset"}       # Zenodo resource type; "" = all types

    def headers(self):
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def search(self, query, token, cap):
        size = 100 if self.key else 25  # anonymous requests are limited to 25 a page
        params = {"q": query, "size": size, "page": int(token or 1)}
        if self.opts["type"]:
            params["type"] = self.opts["type"]
        j = self.get(API, params=params)
        hits = j["hits"]["hits"]
        total = j["hits"]["total"]
        recs = []
        for h in hits:
            m = h.get("metadata", {})
            recs.append(Record(
                self.name, h.get("doi") or str(h["id"]), m.get("title", ""),
                h.get("links", {}).get("self_html") or h.get("doi_url", ""),
                f"{strip_html(m.get('description'))} {' '.join(m.get('keywords') or [])}",
                kind="dataset" if (m.get("resource_type") or {}).get("type") == "dataset" else
                (m.get("resource_type") or {}).get("type", "record"),
                extra={"created": h.get("created", ""),
                       "resource_type": (m.get("resource_type") or {}).get("type", "")}))
        return Page(recs, next_page(token, len(hits), size, total), total)
