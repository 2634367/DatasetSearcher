"""figshare items (default: datasets, item_type 3). The search API returns
titles only and no total, so Page.total is None. Title-only matching and no
OR operator, so PHRASE syntax: one quoted query per spelling."""
from ..records import Page, Record
from ..syntax import PHRASE
from .base import Provider, next_page

API = "https://api.figshare.com/v2/articles/search"
SIZE = 1000


class Figshare(Provider):
    name = "figshare"
    kind = "datasets"
    syntax = PHRASE
    retry_status = (403,)   # its firewall answers bursts with a 403 page; the same query works later
    keys = ("figshare",)
    home = "https://figshare.com"
    options = {"item_type": 3}          # 3 = dataset; 0 = all item types

    def headers(self):
        return {"Authorization": f"token {self.key}"} if self.key else {}

    def search(self, query, token, cap):
        body = {"search_for": query, "page": int(token or 1), "page_size": SIZE}
        if self.opts["item_type"]:
            body["item_type"] = int(self.opts["item_type"])
        j = self.get(API, "POST", json_body=body)
        recs = [Record(self.name, x.get("doi") or str(x["id"]), x.get("title", ""),
                       x.get("url_public_html") or x.get("url", ""),
                       extra={"published": x.get("published_date", ""), "id": x["id"],
                              "doi": x.get("doi", "")})
                for x in j]
        return Page(recs, next_page(token, len(j), SIZE), None)
