"""Kaggle datasets (public API, 20 a page, page-number paging). Auth is HTTP
basic with username:key; the config's `kaggle` key resolves to that pair."""
import base64

from ..records import Page, Record, strip_html
from ..syntax import PHRASE
from .base import Provider, next_page

API = "https://www.kaggle.com/api/v1/datasets/list"
SIZE = 20


class Kaggle(Provider):
    name = "kaggle"
    kind = "datasets"
    syntax = PHRASE.with_(quote="")     # keyword search, quoting not documented: send bare words
    keys = ("kaggle",)
    requires_key = True
    min_interval = 1.0
    retry_status = (404,)   # throttling answers 404 with an HTML page; the same query works later
    home = "https://www.kaggle.com/datasets"

    def headers(self):
        return {"Authorization": "Basic " + base64.b64encode(self.key.encode()).decode()}

    def search(self, query, token, cap):
        rows = self.get(API, params={"search": query, "page": int(token or 1)})
        recs = []
        for x in rows:
            tags = [t.get("name") or t.get("ref", "") if isinstance(t, dict) else str(t)
                    for t in x.get("tags") or []]
            recs.append(Record(
                self.name, x["ref"], x.get("title", ""),
                x.get("url") or f"https://www.kaggle.com/datasets/{x['ref']}",
                " ".join(filter(None, [x.get("subtitle"), strip_html(x.get("description")), *tags])),
                extra={"downloads": x.get("downloadCount"), "votes": x.get("voteCount"),
                       "updated": x.get("lastUpdated", ""), "bytes": x.get("totalBytes")}))
        return Page(recs, next_page(token, len(rows), SIZE))
