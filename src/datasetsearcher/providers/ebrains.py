"""EBRAINS Knowledge Graph datasets, through the public search service behind
search.kg.ebrains.eu (no account or token needed for the public group). The
whole dataset list (about 1200) is fetched with the wildcard query and screened
locally; the next page is the cursor of the last hit."""
from ..records import Page, Record, strip_html
from ..syntax import LOCAL
from .base import Provider

API = "https://search.kg.ebrains.eu/api/search"
SIZE = 100


class EBRAINS(Provider):
    name = "ebrains"
    kind = "datasets"
    mode = "enumerate"
    syntax = LOCAL
    home = "https://search.kg.ebrains.eu"

    def search(self, query, token, cap):
        params = {"group": "public", "type": "Dataset", "q": "*", "size": SIZE}
        if token:
            params["cursor"] = token
        j = self.get(API, "POST", params=params, json_body={})
        hits = j.get("hits") or []
        recs = []
        for h in hits:
            f = h.get("fields")
            f = f if isinstance(f, dict) else {}  # a plain list of field names without a query
            desc = (f.get("description") or {}).get("value", "")
            tags = (h.get("tags") or {}).get("data") or []
            recs.append(Record(
                self.name, h["id"], h.get("title") or "",
                f"https://search.kg.ebrains.eu/instances/{h['id']}",
                f"{strip_html(desc)} {' '.join(tags)}".strip(),
                extra={"released": (f.get("releasedAt") or {}).get("value", ""),
                       "access": (f.get("accessibility") or {}).get("value", ""),
                       "custodians": [c.get("value", "") for c in f.get("custodians") or []]}))
        nxt = next((h["cursor"] for h in reversed(hits) if h.get("cursor")), None) \
            if len(hits) >= SIZE else None
        return Page(recs, nxt, j.get("total"))
