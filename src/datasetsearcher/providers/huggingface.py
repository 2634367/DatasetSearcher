"""Hugging Face Hub datasets. The search is a plain substring match on the
repo id (no quotes, no OR). Pages are `limit` + `skip` (undocumented but
stable; `offset` is ignored). The Link-header cursor is not needed."""
from ..records import Page, Record
from ..syntax import SUBSTRING
from .base import Provider, next_offset

API = "https://huggingface.co/api/datasets"
SIZE = 100


class HuggingFace(Provider):
    name = "huggingface"
    kind = "datasets"
    syntax = SUBSTRING
    keys = ("huggingface",)
    home = "https://huggingface.co/datasets"

    def headers(self):
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def search(self, query, token, cap):
        skip = int(token or 0)
        rows = self.get(API, params={"search": query, "full": "true",
                                     "limit": SIZE, "skip": skip})
        recs = []
        for x in rows:
            card = x.get("cardData") or {}
            bits = [card.get("pretty_name"), x.get("description"), *(x.get("tags") or []),
                    *[str(v) for k in ("task_categories", "language", "task_ids")
                      for v in (card.get(k) if isinstance(card.get(k), list) else [card.get(k)] if card.get(k) else [])]]
            recs.append(Record(
                self.name, x["id"], card.get("pretty_name") or x["id"],
                f"https://huggingface.co/datasets/{x['id']}",
                " ".join(str(b) for b in bits if b),
                extra={"downloads": x.get("downloads"), "likes": x.get("likes"),
                       "updated": x.get("lastModified", ""), "gated": x.get("gated")}))
        return Page(recs, next_offset(token, len(rows), SIZE))
