"""OSF public projects whose title or description contains the term.
OSF only filters by substring, so each spelling is its own query; the
next-page link is the paging token."""
from ..records import Page, Record
from ..syntax import SUBSTRING
from .base import Provider

API = "https://api.osf.io/v2/nodes/"


class OSF(Provider):
    name = "osf"
    kind = "datasets"
    syntax = SUBSTRING
    keys = ("osf",)
    retry_status = (401,)  # OSF sends stray 401s under load
    home = "https://osf.io"

    def headers(self):
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def search(self, query, token, cap):
        if token:
            j = self.get(token)
        else:
            j = self.get(API, params={"filter[title,description][icontains]": query,
                                      "page[size]": 100})
        recs = [Record(self.name, x["id"], x["attributes"].get("title", ""),
                       f"https://osf.io/{x['id']}", x["attributes"].get("description") or "",
                       extra={"category": x["attributes"].get("category", ""),
                              "created": x["attributes"].get("date_created", "")})
                for x in j["data"]]
        return Page(recs, j["links"].get("next"), j["links"]["meta"]["total"])
