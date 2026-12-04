"""OpenNeuro: every public dataset is listed and screened locally (name, task
names, README), not searched. The deep pass reads, for each task-fMRI dataset,
the top-level task sidecars and descriptions, the first subject's *_bold.json
and the values in its *_events.tsv, and open papers that cite the accession.

Citing papers are found with one Europe PMC search per dataset, or, with the
batch_papers option, one search for many accessions at once: each returned
paper's full text is read to see which of them it mentions, up to
papers_per_record per dataset. A dataset still short of papers when a batch's
budget (twice the papers it could use) runs out, or after a paper in its batch
could not be read, gets its own search; a batch whose search fails leaves all
its datasets to their own searches."""
import csv
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor

from ..http import Stopped
from ..records import Page, Record
from ..syntax import LOCAL
from .base import Provider
from .europepmc import fulltext, papers_mentioning, papers_mentioning_any

GQL = "https://openneuro.org/crn/graphql"
S3 = "https://s3.amazonaws.com/openneuro.org"
Q = ("query($a:String){datasets(first:100,after:$a,orderBy:{created:ascending})"
     "{pageInfo{hasNextPage endCursor count}edges{node{id created latestSnapshot"
     "{tag description{Name} summary{tasks modalities primaryModality} readme}}}}}")


class OpenNeuro(Provider):
    name = "openneuro"
    kind = "datasets"
    mode = "enumerate"
    syntax = LOCAL
    home = "https://openneuro.org"
    deep_workers = 16   # S3 is fast; Europe PMC lookups queue on their own pace
    options = {"papers_per_record": 3,
               "batch_papers": 0}   # datasets per combined Europe PMC search; 0 = one each

    def search(self, query, token, cap):
        d = self.get(GQL, "POST", json_body={"query": Q, "variables": {"a": token}})
        d = d["data"]["datasets"]
        recs = []
        for e in d["edges"]:
            n = e and e.get("node")
            if not n:
                continue  # deleted dataset
            s = n.get("latestSnapshot") or {}
            summ = s.get("summary") or {}
            tasks = summ.get("tasks") or []
            recs.append(Record(
                self.name, n["id"], (s.get("description") or {}).get("Name", ""),
                f"https://openneuro.org/datasets/{n['id']}",
                f"{' '.join(tasks)} {s.get('readme') or ''}",
                extra={"tasks": tasks, "modalities": summ.get("modalities") or [],
                       "snapshot": s.get("tag", ""), "created": n.get("created", "")}))
        info = d["pageInfo"]
        return Page(recs, info["endCursor"] if info["hasNextPage"] else None, info.get("count"))

    # -------- deep
    def deep_targets(self, records):
        out = []
        for r in records:
            mods = " ".join(r.extra.get("modalities") or []).lower()
            tasks = [t for t in r.extra.get("tasks") or [] if not re.match(r"rest", t, re.I)]
            if "mri" in mods and tasks:
                out.append(r)
        return out

    def prefetch(self, records, progress):
        size, n = int(self.opts["batch_papers"]), int(self.opts["papers_per_record"])
        self._papers = {}
        if size < 2 or not n or not records:
            return
        ids = [r.id for r in records]
        groups = [ids[i:i + size] for i in range(0, len(ids), size)]
        step = progress(len(groups))

        def one(group):
            try:
                self._papers.update(self._batch(group, n))
            except Stopped:
                raise
            except Exception:  # this group's datasets get their own searches in deep()
                pass
            step(1)

        with ThreadPoolExecutor(max(1, self.deep_workers)) as ex:
            list(ex.map(one, groups))

    def _batch(self, ids, n):
        """{accession: PMCIDs} for the accessions one combined search settles."""
        budget = len(ids) * n * 2
        pmcids = papers_mentioning_any(self, ids, budget)
        need = {i.lower(): [] for i in ids}
        pat = re.compile(r"(?<![0-9a-z])(" + "|".join(map(re.escape, need)) + r")(?!\d)", re.I)
        missed = False   # a paper that could not be read may have mentioned any accession
        for pmcid in pmcids:
            if all(len(v) >= n for v in need.values()):
                break
            try:
                text = fulltext(self, pmcid)
            except Stopped:
                raise
            except Exception:
                missed = True
                continue
            for acc in {m.lower() for m in pat.findall(text)}:
                if len(need[acc]) < n:
                    need[acc].append(pmcid)
        seen_all = len(pmcids) < budget and not missed
        return {i: need[i.lower()] for i in ids if seen_all or len(need[i.lower()]) >= n}

    def deep(self, record):
        parts = [self._files_text(record.id)]
        n = int(self.opts["papers_per_record"])
        if n:
            found = getattr(self, "_papers", {}).get(record.id)
            for pmcid in found if found is not None else papers_mentioning(self, record.id, n):
                parts.append(f"[paper {pmcid}] " + fulltext(self, pmcid))
        return "\n".join(p for p in parts if p)

    def _s3_list(self, prefix):
        t = self.get(S3, as_json=False, ok404=True,
                     params={"list-type": "2", "prefix": prefix, "delimiter": "/"}) or ""
        return (re.findall(r"<Key>([^<]+)</Key>", t),
                re.findall(r"<Prefix>([^<]+)</Prefix>", t)[1:])

    def _file(self, key):
        return self.get(f"{S3}/{key}", as_json=False, ok404=True) or ""

    def _files_text(self, ds):
        out = []
        keys, dirs = self._s3_list(ds + "/")
        for k in keys:
            if re.search(r"(task-[^/]*\.json|task_?desc[^/]*|[^/]*\.md)$", k, re.I):
                out.append(f"[{k.split('/', 1)[-1]}] " + self._file(k))
        for sub in [x for x in dirs if "/sub-" in x][:1]:
            _, sd = self._s3_list(sub)
            funcs = [x for x in sd if x.endswith("func/")]
            if not funcs and sd:  # sessions
                _, sd2 = self._s3_list(sd[0])
                funcs = [x for x in sd2 if x.endswith("func/")]
            for f in funcs[:1]:
                fk, _ = self._s3_list(f)
                seen = set()
                for k in fk:
                    task = (re.search(r"task-([^_]+)", k) or [None, None])[1]
                    kind = "j" if k.endswith("_bold.json") else "e" if k.endswith("_events.tsv") else None
                    if not kind or (kind, task) in seen:
                        continue
                    seen.add((kind, task))
                    t = self._file(k)
                    if kind == "j":
                        try:
                            j = json.loads(t)
                        except ValueError:
                            j = {}
                        out.append(" ".join(str(j.get(x, "")) for x in
                                            ("TaskName", "TaskDescription", "Instructions",
                                             "CogAtlasID", "CogPOID")))
                    else:
                        rows = list(csv.reader(io.StringIO(t), delimiter="\t"))[1:]
                        vals = {v for r in rows for v in r
                                if not re.fullmatch(r"[-\d.eE+naN/]*", v)}
                        out.append(f"task-{task} events: " + " | ".join(sorted(vals))[:5000])
        return "\n".join(out)
