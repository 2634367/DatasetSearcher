"""Runs a search: builds the task list, works through it provider by provider
in parallel with progress bars, and stops, resumes and cancels cleanly.

Ctrl-C once: finish the requests in flight, save, stop (resume later).
Ctrl-C twice: quit at once (the page in flight is fetched again on resume).
`dsearch stop` / `dsearch cancel` from another terminal do the same through
STOP / CANCEL files in the run folder.
"""
from __future__ import annotations

import datetime as dt
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import yaml
from tqdm.auto import tqdm

from . import output
from .config import Config
from .http import HTTPError, Http, Stopped
from .providers import registry
from .runstate import RunState
from .searchfile import ProviderPlan, Search, parse_search
from .syntax import pack

ENUMERATE_QUERY = "(all records)"


def new_run_folder(cfg: Config, search: Search) -> Path:
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    folder = cfg.output_dir / search.name / stamp
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def task_rows(search: Search, plans: list[ProviderPlan], reg: dict) -> list[tuple]:
    rows = []
    for p in plans:
        cls = reg[p.name]
        if cls.mode == "enumerate":
            rows.append((p.name, "search", "", ENUMERATE_QUERY))
        elif p.use_terms:
            rows += [(p.name, "search", "; ".join(t.text for t in ts), q)
                     for ts, q in pack(search.sent_terms(), cls.syntax, search.variants)]
        rows += [(p.name, "search", "", q) for q in p.queries]
    return rows


class Runner:
    def __init__(self, cfg: Config, folder: Path, quiet: bool = False):
        self.cfg, self.folder, self.quiet = cfg, Path(folder), quiet
        self.state = RunState(self.folder)
        self.search = parse_search(yaml.safe_load((self.folder / "search.yaml").read_text()),
                                   self.folder / "search.yaml")
        self.reg = registry()
        self.plans = [ProviderPlan(**d) for d in self.state.get("plans", [])]
        self.stop = threading.Event()
        self.http = Http(cfg.cache_dir, cfg.contact, cfg.cache_days, stop=self.stop)
        self.providers = {}
        self.paused: dict[str, str] = {}
        self._bars: dict[str, tqdm] = {}
        self._bar_lock = threading.Lock()

    # -------- set-up
    @classmethod
    def create(cls, cfg: Config, search: Search, plans: list[ProviderPlan], **kw) -> "Runner":
        folder = new_run_folder(cfg, search)
        (folder / "search.yaml").write_text(yaml.safe_dump(search.raw, sort_keys=False, allow_unicode=True))
        st = RunState(folder)
        st.set("name", search.name)
        st.set("search_file", str(search.path.resolve()) if search.path else "")
        st.set("created", dt.datetime.now().isoformat(timespec="seconds"))
        st.set("plans", [p.__dict__ for p in plans])
        st.set("status", "new")
        st.add_tasks(task_rows(search, plans, registry()))
        st.close()
        return cls(cfg, folder, **kw)

    def _provider(self, plan: ProviderPlan):
        if plan.name not in self.providers:
            cls = self.reg[plan.name]
            opts = {**self.cfg.provider_options(plan.name), **plan.options}
            self.providers[plan.name] = cls(self.http, self.cfg.keys_for(cls), opts, self.cfg.contact)
        return self.providers[plan.name]

    # -------- control
    def _watch(self) -> None:
        while not self.stop.is_set():
            if self.state.flag("STOP").exists() or self.state.flag("CANCEL").exists():
                self.stop.set()
                self._say("stop requested: finishing requests in flight...")
            time.sleep(0.5)

    def _on_sigint(self, *_):
        if self.stop.is_set():
            signal.signal(signal.SIGINT, signal.default_int_handler)
            raise KeyboardInterrupt
        self.stop.set()
        self._say("stopping: finishing requests in flight (Ctrl-C again to quit now)...")

    def _say(self, msg: str) -> None:
        if not self.quiet:
            tqdm.write(msg)

    # -------- progress
    def _bar(self, name: str, stage: str, total, initial: int, unit: str) -> tqdm:
        with self._bar_lock:
            b = tqdm(total=total, initial=initial, desc=f"{name:<16}"[:16] + {"deep": " deep", "prep": " batch"}.get(stage, ""),
                     unit=unit, position=len(self._bars), leave=True, disable=self.quiet,
                     dynamic_ncols=True)
            self._bars[f"{name}/{stage}"] = b
            return b

    def _close_bars(self) -> None:
        for b in self._bars.values():
            b.close()
        self._bars.clear()

    # -------- work
    def _run_search(self, plan: ProviderPlan) -> None:
        prov = self._provider(plan)
        cls = self.reg[plan.name]
        all_tasks = self.state.tasks(plan.name, "search")
        todo = [t for t in all_tasks if t["status"] != "done"]
        enum = cls.mode == "enumerate"
        cap = None if enum else int(plan.cap or self.cfg.default("cap"))
        if enum:
            t0 = all_tasks[0] if all_tasks else {"reported": None, "retrieved": 0}
            bar = self._bar(plan.name, "search", t0["reported"], t0["retrieved"] or 0, "rec")
        else:
            bar = self._bar(plan.name, "search", len(all_tasks), len(all_tasks) - len(todo), "q")
        fails = 0
        while todo:
            t = todo.pop(0)
            if self.stop.is_set():
                break
            token, got = t["token"], t["retrieved"] or 0
            try:
                while not self.stop.is_set():
                    room = None if cap is None else cap - got
                    page = prov.search(t["query"], token, room if room is not None else 1000)
                    more = self._split(plan, t, page, cap) if token is None and not enum else []
                    done = bool(more) or page.next is None or (room is not None and len(page.records) >= room)
                    got += self.state.save_page(t["id"], page.records, page.next, page.total, done, room)
                    if more:  # too many hits for one query: ask for its terms in smaller queries
                        todo[:0] = more
                        bar.total += len(more)
                    if enum:
                        if page.total and bar.total != page.total:
                            bar.total = page.total
                        bar.update(len(page.records))
                    if done:
                        break
                    token = page.next
                if not enum and not self.stop.is_set():
                    bar.update(1)
                bar.set_postfix(hits=self.state.hit_count(plan.name), refresh=False)
                fails = 0
            except Stopped:
                break
            except Exception as e:
                more = [] if isinstance(e, HTTPError) and e.status in (401, 403, 429) else self._split(plan, t)
                if more:  # the site refused a long ORed query: try its halves
                    self.state.done(t["id"])
                    todo[:0] = more
                    bar.total += len(more)
                    continue
                fails += 1
                self.state.fail(t["id"], f"{type(e).__name__}: {e}")
                bar.set_postfix(hits=self.state.hit_count(plan.name), failed=fails, refresh=False)
                auth = isinstance(e, HTTPError) and e.status in (401, 403)
                if auth or fails >= int(self.cfg.default("max_failures")):
                    self.paused[plan.name] = f"{type(e).__name__}: {e}"[:200]
                    self._say(f"{plan.name}: paused after {fails} failure(s): {self.paused[plan.name]}")
                    break

    def _split(self, plan: ProviderPlan, task: dict, page=None, cap=None) -> list[dict]:
        """For an ORed query whose hits pass the cap (or that the site refused,
        page None): new tasks for each half of its terms, halved again if
        needed, so nothing is cut off."""
        names = (task["term"] or "").split("; ")
        if len(names) < 2 or (page is not None and (cap is None or not page.total or page.total <= cap)):
            return []
        by_text = {t.text: t for t in self.search.terms}
        terms = [by_text[n] for n in names if n in by_text]
        syntax, mid = self.reg[plan.name].syntax, len(terms) // 2
        rows = [(plan.name, "search", "; ".join(x.text for x in ts), q)
                for half in (terms[:mid], terms[mid:]) for ts, q in pack(half, syntax, self.search.variants)]
        self.state.add_tasks(rows)
        queries = {q for *_, q in rows}
        return [x for x in self.state.tasks(plan.name, "search", "todo") if x["query"] in queries]

    def _run_deep(self, plan: ProviderPlan) -> None:
        prov = self._provider(plan)
        recs = {r.id: r for r in self.state.records(plan.name)}
        targets = prov.deep_targets(recs.values())
        self.state.add_tasks([(plan.name, "deep", r.id, r.id) for r in targets])
        tasks = self.state.tasks(plan.name, "deep")
        todo = [t for t in tasks if t["status"] != "done"]
        try:
            prov.prefetch([recs[t["query"]] for t in todo],
                          lambda total: self._bar(plan.name, "prep", total, 0, "batch").update)
        except Stopped:
            return
        except Exception as e:  # deep() then does each record the slow way
            self._say(f"{plan.name}: batch step failed, reading records one by one: "
                      f"{type(e).__name__}: {e}"[:200])
        bar = self._bar(plan.name, "deep", len(tasks), len(tasks) - len(todo), "rec")

        def one(t):
            if self.stop.is_set():
                return
            try:
                text = prov.deep(recs[t["query"]])
                self.state.set_deep(plan.name, t["query"], text, t["id"])
                bar.update(1)
            except Stopped:
                pass
            except Exception as e:
                self.state.fail(t["id"], f"{type(e).__name__}: {e}")

        with ThreadPoolExecutor(max(1, prov.deep_workers)) as ex:
            futs = [ex.submit(one, t) for t in todo]
            wait(futs)

    def _stage(self, stage: str, plans: list[ProviderPlan]) -> None:
        fn = self._run_search if stage == "search" else self._run_deep
        with ThreadPoolExecutor(max(1, min(len(plans), int(self.cfg.default("workers"))))) as ex:
            futs = {ex.submit(fn, p): p for p in plans}
            pending = set(futs)
            while pending:
                _, pending = wait(pending, timeout=0.5)
            for f, p in futs.items():
                if f.exception():
                    self.paused[p.name] = f"{type(f.exception()).__name__}: {f.exception()}"

    def run(self) -> str:
        """Run (or resume) to the end or until stopped. Returns the final status."""
        st = self.state
        if st.status == "cancelled":
            raise RuntimeError("this run was cancelled; start a new one")
        st.acquire()
        st.clear_flags()
        st.reset_failed()
        st.set("status", "running")
        st.set("resumed" if st.get("started") else "started", dt.datetime.now().isoformat(timespec="seconds"))
        old = signal.signal(signal.SIGINT, self._on_sigint) \
            if threading.current_thread() is threading.main_thread() else None
        watcher = threading.Thread(target=self._watch, daemon=True)
        watcher.start()
        try:
            missing = [p for p in self.plans if self.reg[p.name].requires_key
                       and not any(self.cfg.key(k) for k in self.reg[p.name].keys)]
            for p in missing:
                self.paused[p.name] = f"needs a key: {', '.join(self.reg[p.name].keys)} in config.yaml"
                self._say(f"{p.name}: skipped, {self.paused[p.name]}")
            plans = [p for p in self.plans if p not in missing]
            self._stage("search", plans)
            deep = [p for p in plans if p.deep and p.name not in self.paused]
            if deep and not self.stop.is_set():
                self._close_bars()
                self._stage("deep", deep)
        finally:
            self._close_bars()
            was_stopped = self.stop.is_set()
            self.stop.set()
            if old is not None:
                signal.signal(signal.SIGINT, old)
            cancelled = st.flag("CANCEL").exists()
            status = ("cancelled" if cancelled else
                      "stopped" if was_stopped and self._unfinished() else "done")
            st.set("status", status)
            st.set("paused", self.paused)
            st.set("finished" if status != "stopped" else "stopped_at",
                   dt.datetime.now().isoformat(timespec="seconds"))
            st.clear_flags()
            output.write(st, self.search, self.reg, self.cfg)
            st.release()
        return status

    def _unfinished(self) -> bool:
        return any(t["status"] == "todo" for t in self.state.tasks())
