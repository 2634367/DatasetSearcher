"""NeuroVault collections (statistical maps shared with papers). The whole
archive is listed by offset and screened locally: the text is the description
plus every other text field of the collection (DOI, journal, methods)."""
from ..records import Page, Record, strip_html
from ..syntax import LOCAL
from .base import Provider, next_offset

API = "https://neurovault.org/api/collections/"
SKIP = {"url", "download_url", "name", "owner_name", "add_date", "modify_date", "doi_add_date"}
SIZE = 100


class NeuroVault(Provider):
    name = "neurovault"
    kind = "datasets"
    mode = "enumerate"
    syntax = LOCAL
    home = "https://neurovault.org"

    def search(self, query, token, cap):
        j = self.get(API, params={"limit": SIZE, "offset": int(token or 0)})
        recs = []
        for c in j["results"]:
            text = " ".join(strip_html(v) for k, v in c.items()
                            if isinstance(v, str) and v.strip() and k not in SKIP)
            recs.append(Record(
                self.name, str(c["id"]), c.get("name") or "",
                f"https://neurovault.org/collections/{c['id']}/", text,
                extra={"doi": c.get("DOI") or "", "paper_url": c.get("paper_url") or "",
                       "images": c.get("number_of_images"), "created": c.get("add_date") or ""}))
        return Page(recs, next_offset(token, len(j["results"]), SIZE, j.get("count")), j.get("count"))
