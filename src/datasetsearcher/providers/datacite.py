"""DataCite DOIs of one resource type (default: dataset) from every DOI
repository. Cursor paging: the next link is the token. Lucene syntax."""
from ..records import Page, Record, strip_html
from ..syntax import LUCENE
from .base import Provider

API = "https://api.datacite.org/dois"


class DataCite(Provider):
    name = "datacite"
    kind = "datasets"
    syntax = LUCENE.with_(near="~{n}")   # proximity phrases checked live
    home = "https://datacite.org"
    options = {"resource_type": "dataset"}      # DataCite resource-type-id; "" = all types

    def search(self, query, token, cap):
        if token:
            j = self.get(token)
        else:
            params = {"query": query, "page[size]": max(1, min(1000, cap)),
                      "page[cursor]": 1, "disable-facets": "true"}
            if self.opts["resource_type"]:
                params["resource-type-id"] = self.opts["resource_type"]
            j = self.get(API, params=params)
        recs = []
        for x in j["data"]:
            a = x["attributes"]
            desc = " ".join(strip_html(d.get("description")) for d in a.get("descriptions") or [])
            subjects = " ".join((s.get("subject") or "") for s in a.get("subjects") or [])
            title = (a.get("titles") or [{}])[0].get("title", "")
            recs.append(Record(
                self.name, x["id"], title, f"https://doi.org/{x['id']}",
                f"{desc} {subjects} publisher: {a.get('publisher') or ''}".strip(),
                extra={"publisher": a.get("publisher"), "year": a.get("publicationYear"),
                       "created": a.get("created", ""), "doi": x["id"]}))
        nxt = j.get("links", {}).get("next") if j["data"] else None
        return Page(recs, nxt, j.get("meta", {}).get("total"))
