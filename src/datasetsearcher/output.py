"""Writes a run's files from its state, every time the run stops or ends:

    log.csv      one row per query sent: site, query, term, reported, retrieved, status
                 (the PRISMA-style record: repository, exact query, hits)
    hits.csv     one row per unique record kept, with the terms found in its own
                 text (matched), in files/full text read by the deep pass
                 (deep_matched) and proximity phrases (near)
    hits.jsonl   the same rows with every provider field
    linked.csv   data records named in matching papers (paper indexes only)
    run.yaml     status, dates, per-provider counts, the exact search used
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict

import yaml

from .records import extract_accessions


def _relevant(r) -> bool:
    return bool(r["matched"] or r["deep_matched"] or r["near"])


def rows(state, search, reg) -> list[dict]:
    matcher = search.matcher()
    queries = state.record_queries()
    out = []
    for rec in state.records():
        deep = rec.extra.pop("_deep", "")
        text = f"{rec.title} {rec.text}"
        matched = matcher.find(text)
        deep_matched = [t for t in matcher.find(deep) if t not in matched] if deep else []
        near = sorted({f"{n.name}: {p}" for n in search.near for p in n.find(f"{text} {deep}")})
        row = {"site": rec.provider, "id": rec.id, "title": " ".join(rec.title.split()),
               "url": rec.url, "kind": rec.kind, "matched": matched,
               "deep_matched": deep_matched, "near": near,
               "queries": sorted(set(queries.get((rec.provider, rec.id), []))),
               "description": " ".join(rec.text.split())[:1500],
               "extra": rec.extra, "_text": f"{text} {deep}"}
        cls = reg.get(rec.provider)
        enumerated = cls is not None and cls.mode == "enumerate"
        if (enumerated or search.keep == "matched") and not _relevant(row):
            continue
        if search.filters and not all(f.passes(row["_text"]) for f in search.filters):
            continue
        out.append(row)
    out.sort(key=lambda r: (r["site"], -len(r["matched"]) - len(r["deep_matched"]), r["title"].lower()))
    return out


def linked(hits: list[dict]) -> list[dict]:
    """Data records named in papers that matched."""
    found: dict[tuple, dict] = {}
    for h in hits:
        if h["kind"] != "paper" or not _relevant(h):
            continue
        for site, rid in extract_accessions(h["_text"]):
            r = found.setdefault((site, rid), {"site": site, "id": rid, "papers": [],
                                               "terms": set()})
            r["papers"].append(f"{h['site']}:{h['id']}")
            r["terms"] |= set(h["matched"] + h["deep_matched"])
    return [{"site": s, "id": i, "n_papers": len(r["papers"]), "papers": "; ".join(sorted(r["papers"])),
             "terms": "; ".join(sorted(r["terms"]))}
            for (s, i), r in sorted(found.items(), key=lambda kv: (-len(kv[1]["papers"]), kv[0]))]


def write(state, search, reg, cfg) -> dict:
    folder = state.folder
    tasks = state.tasks()
    with open(folder / "log.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["site", "stage", "query", "term", "reported", "retrieved", "status", "error"])
        w.writeheader()
        for t in tasks:
            if t["stage"] == "search":
                w.writerow({"site": t["provider"], "stage": t["stage"], "query": t["query"],
                            "term": t["term"], "reported": t["reported"], "retrieved": t["retrieved"],
                            "status": t["status"], "error": t["error"] or ""})
        deep = defaultdict(lambda: {"done": 0, "todo": 0, "failed": 0})
        for t in tasks:
            if t["stage"] == "deep":
                deep[t["provider"]][t["status"]] += 1
        for p, d in deep.items():
            w.writerow({"site": p, "stage": "deep", "query": "(files / full text of listed records)",
                        "reported": sum(d.values()), "retrieved": d["done"],
                        "status": "done" if not d["todo"] and not d["failed"] else "partial",
                        "error": f"{d['failed']} failed" if d["failed"] else ""})

    hits = rows(state, search, reg)
    cols = ["site", "id", "title", "url", "kind", "matched", "deep_matched", "near", "queries", "description"]
    with open(folder / "hits.csv", "w", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        for h in hits:
            w.writerow({c: "; ".join(h[c]) if isinstance(h[c], list) else h[c] for c in cols})
    with open(folder / "hits.jsonl", "w") as f:
        for h in hits:
            f.write(json.dumps({k: v for k, v in h.items() if k != "_text"}, default=str) + "\n")
    links = linked(hits)
    if links:
        with open(folder / "linked.csv", "w", newline="") as f:
            w = csv.DictWriter(f, list(links[0]))
            w.writeheader()
            w.writerows(links)

    per = {}
    for p in sorted({t["provider"] for t in tasks}):
        ts = [t for t in tasks if t["provider"] == p and t["stage"] == "search"]
        H = [h for h in hits if h["site"] == p]
        per[p] = {"queries": len(ts), "done": sum(t["status"] == "done" for t in ts),
                  "failed": sum(t["status"] == "failed" for t in ts),
                  "reported": sum(t["reported"] or 0 for t in ts),
                  "unique": state.hit_count(p), "kept": len(H),
                  "matched": sum(bool(h["matched"] or h["deep_matched"]) for h in H)}
    unfinished = any(t["status"] != "done" for t in tasks)
    meta = {k: state.get(k) for k in ("name", "search_file", "created", "started", "resumed",
                                      "stopped_at", "finished", "status", "paused")}
    meta["partial"] = unfinished
    meta["providers"] = per
    meta["linked_records"] = len(links)
    meta["contact_sent"] = bool(cfg.contact)
    meta["search"] = search.raw
    (folder / "run.yaml").write_text(yaml.safe_dump(meta, sort_keys=False, allow_unicode=True))
    return meta


def table(meta: dict) -> str:
    lines = [f"{'site':<16} {'queries':>7} {'failed':>6} {'reported':>9} {'unique':>7} {'kept':>6} {'matched':>7}"]
    for p, d in meta["providers"].items():
        lines.append(f"{p:<16} {d['queries']:>7} {d['failed']:>6} {d['reported']:>9} "
                     f"{d['unique']:>7} {d['kept']:>6} {d['matched']:>7}")
    return "\n".join(lines)
