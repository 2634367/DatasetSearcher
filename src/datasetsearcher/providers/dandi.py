"""DANDI Archive: every published, public dandiset is listed and screened
locally. The list has no descriptions, so each dandiset's draft metadata
(description, keywords, anatomy, species, approach) is fetched too: one list
request plus one metadata request per dandiset on the page."""
from ..records import Page, Record, strip_html
from ..syntax import LOCAL
from .base import Provider, next_page

API = "https://api.dandiarchive.org/api/dandisets/"
SIZE = 50


def _names(items):
    return [x.get("name", "") if isinstance(x, dict) else str(x) for x in items or []]


class DANDI(Provider):
    name = "dandi"
    kind = "datasets"
    mode = "enumerate"
    syntax = LOCAL
    home = "https://dandiarchive.org"

    def search(self, query, token, cap):
        j = self.get(API, params={"page": int(token or 1), "page_size": SIZE,
                                  "draft": "false", "embargoed": "false"})
        recs = []
        for d in j["results"]:
            ident = d["identifier"]
            info = self.get(f"{API}{ident}/versions/draft/info/", ok404=True) or {}
            m = info.get("metadata") or {}
            s = m.get("assetsSummary") or {}
            text = " ".join(
                [strip_html(m.get("description")), *(m.get("keywords") or []),
                 *_names(m.get("about")), *_names(s.get("species")), *_names(s.get("approach")),
                 *_names(s.get("measurementTechnique")), *(s.get("variableMeasured") or [])])
            pub = d.get("most_recent_published_version") or {}
            recs.append(Record(
                self.name, ident, m.get("name") or info.get("name") or pub.get("name", ""),
                f"https://dandiarchive.org/dandiset/{ident}", text,
                extra={"created": d.get("created", ""), "version": pub.get("version", ""),
                       "assets": pub.get("asset_count"), "size": pub.get("size"),
                       "subjects": s.get("numberOfSubjects"),
                       "license": m.get("license") or []}))
        return Page(recs, next_page(token, len(j["results"]), SIZE, j.get("count")), j.get("count"))
