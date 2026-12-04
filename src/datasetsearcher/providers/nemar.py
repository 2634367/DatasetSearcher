"""NEMAR: EEG, MEG, iEEG and EMG datasets in BIDS. Its public JSON catalog
(api.nemar.org) is listed by offset and screened locally. It holds NEMAR's own
datasets (nmXXXXXX) and mirrors of OpenNeuro ones (onXXXXXX, source
"openneuro"), so some records also appear under the openneuro provider."""
from ..records import Page, Record, strip_html
from ..syntax import LOCAL
from .base import Provider, next_offset

API = "https://api.nemar.org/datasets"
SIZE = 100


class NEMAR(Provider):
    name = "nemar"
    kind = "datasets"
    mode = "enumerate"
    syntax = LOCAL
    home = "https://nemar.org"

    def search(self, query, token, cap):
        j = self.get(API, params={"limit": SIZE, "offset": int(token or 0)})
        rows = j["datasets"]
        recs = []
        for d in rows:
            text = " ".join(str(d.get(k) or "").replace(",", " ") for k in ("tasks", "modalities")) \
                + " " + strip_html(d.get("description"))
            recs.append(Record(
                self.name, d["id"], d.get("name") or "", f"https://nemar.org/dataset/{d['id']}",
                text.strip(),
                extra={"modalities": d.get("modalities"), "tasks": d.get("tasks"),
                       "participants": d.get("participants"), "license": d.get("license"),
                       "doi": d.get("doi"), "source": d.get("source"),
                       "created": d.get("created_at")}))
        total = j.get("total_count")
        return Page(recs, next_offset(token, len(rows), SIZE, total), total)
