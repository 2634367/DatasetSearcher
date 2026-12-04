"""A run's state on disk: results/<search>/<run id>/state.sqlite.

Every query (and every deep read) is a task. Each page fetched is saved with
the task's next-page token in one transaction, so a run stopped at any point
resumes from the page it was on. Outputs are always rebuilt from here, so a
resumed run writes the same files as an uninterrupted one.

Control files in the run folder: STOP (finish in-flight requests and stop),
CANCEL (stop and mark the run cancelled), LOCK (pid of the process running it).
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .records import Record

SCHEMA = """
create table if not exists meta(key text primary key, value text);
create table if not exists tasks(
  id integer primary key,
  provider text not null, stage text not null, term text, query text not null,
  status text not null default 'todo',          -- todo | done | failed
  token text, pages integer default 0, reported integer, retrieved integer default 0,
  attempts integer default 0, error text,
  unique(provider, stage, query));
create table if not exists records(
  provider text not null, id text not null,
  title text, url text, text text, kind text, extra text, deep text,
  primary key(provider, id));
create table if not exists hits(
  provider text not null, id text not null, task integer not null,
  primary key(provider, id, task));
"""


class RunState:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.db = sqlite3.connect(self.folder / "state.sqlite", check_same_thread=False,
                                  isolation_level=None, timeout=30)
        self.db.execute("pragma journal_mode=wal")
        self.db.executescript(SCHEMA)
        self.lock = threading.RLock()  # one connection, shared by threads: every use is locked

    # -------- meta
    def set(self, key: str, value) -> None:
        with self.lock:
            self.db.execute("insert or replace into meta values(?,?)", (key, json.dumps(value)))

    @contextmanager
    def _tx(self):
        with self.lock:
            self.db.execute("begin")
            try:
                yield
            except BaseException:
                self.db.execute("rollback")
                raise
            self.db.execute("commit")

    def _all(self, sql: str, args=()) -> list:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def get(self, key: str, default=None):
        rows = self._all("select value from meta where key=?", (key,))
        row = rows[0] if rows else None
        return json.loads(row[0]) if row else default

    @property
    def status(self) -> str:
        return self.get("status", "new")

    # -------- control files
    def flag(self, name: str) -> Path:
        return self.folder / name

    def request(self, name: str) -> None:
        self.flag(name).write_text(time.strftime("%Y-%m-%d %H:%M:%S"))

    def clear_flags(self) -> None:
        for n in ("STOP", "CANCEL"):
            self.flag(n).unlink(missing_ok=True)

    def acquire(self) -> None:
        lock = self.flag("LOCK")
        if lock.exists():
            try:
                pid = int(lock.read_text().strip())
                os.kill(pid, 0)
                if pid != os.getpid():
                    raise RuntimeError(f"run is already going in process {pid} ({self.folder})")
            except (ValueError, ProcessLookupError, PermissionError):
                pass  # stale lock from a crashed run
        lock.write_text(str(os.getpid()))

    def release(self) -> None:
        self.flag("LOCK").unlink(missing_ok=True)

    def running_pid(self) -> int | None:
        try:
            pid = int(self.flag("LOCK").read_text().strip())
            os.kill(pid, 0)
            return pid
        except (OSError, ValueError):
            return None

    # -------- tasks
    def add_tasks(self, rows: list[tuple[str, str, str, str]]) -> None:
        """rows: (provider, stage, term, query); existing ones are kept."""
        with self._tx():
            self.db.executemany("insert or ignore into tasks(provider, stage, term, query) "
                                "values(?,?,?,?)", rows)

    def reset_failed(self) -> int:
        with self.lock:
            return self.db.execute("update tasks set status='todo', error=null "
                                   "where status='failed'").rowcount

    def tasks(self, provider: str | None = None, stage: str | None = None,
              status: str | None = None) -> list[sqlite3.Row]:
        q, a = "select * from tasks where 1", []
        for col, v in (("provider", provider), ("stage", stage), ("status", status)):
            if v is not None:
                q += f" and {col}=?"
                a.append(v)
        with self.lock:
            cur = self.db.execute(q + " order by id", a)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def save_page(self, task_id: int, records: list[Record], token: str | None,
                  reported: int | None, done: bool, keep: int | None = None) -> int:
        """Store one page and move the task on, atomically. Returns records kept."""
        recs = records if keep is None else records[:keep]
        with self._tx():
            self.db.executemany(
                "insert into records(provider,id,title,url,text,kind,extra) values(?,?,?,?,?,?,?) "
                "on conflict(provider,id) do update set title=excluded.title, url=excluded.url, "
                "text=excluded.text, kind=excluded.kind, extra=excluded.extra",
                [(r.provider, r.id, r.title, r.url, r.text, r.kind, json.dumps(r.extra, default=str))
                 for r in recs])
            self.db.executemany("insert or ignore into hits values(?,?,?)",
                                [(r.provider, r.id, task_id) for r in recs])
            self.db.execute(
                "update tasks set token=?, pages=pages+1, retrieved=retrieved+?, "
                "reported=coalesce(?, reported), status=?, error=null where id=?",
                (token, len(recs), reported, "done" if done else "todo", task_id))
        return len(recs)

    def fail(self, task_id: int, error: str) -> None:
        with self.lock:
            self.db.execute("update tasks set status='failed', attempts=attempts+1, error=? "
                            "where id=?", (error[:500], task_id))

    def done(self, task_id: int) -> None:
        with self.lock:
            self.db.execute("update tasks set status='done', error=null where id=?", (task_id,))

    # -------- records
    def set_deep(self, provider: str, rid: str, text: str, task_id: int) -> None:
        with self._tx():
            self.db.execute("update records set deep=? where provider=? and id=?",
                            (text, provider, rid))
            self.db.execute("update tasks set status='done', error=null, pages=1 where id=?",
                            (task_id,))

    def records(self, provider: str | None = None) -> list[Record]:
        q = "select provider,id,title,url,text,kind,extra,deep from records"
        rows = self._all(q + (" where provider=?" if provider else ""),
                         (provider,) if provider else ())
        out = []
        for p, i, t, u, x, k, e, d in rows:
            r = Record(p, i, t or "", u or "", x or "", k or "", json.loads(e or "{}"))
            r.extra["_deep"] = d or ""
            out.append(r)
        return out

    def record_queries(self) -> dict[tuple[str, str], list[str]]:
        rows = self._all("select h.provider, h.id, t.query from hits h "
                         "join tasks t on t.id=h.task")
        out: dict[tuple[str, str], list[str]] = {}
        for p, i, q in rows:
            out.setdefault((p, i), []).append(q)
        return out

    def hit_count(self, provider: str) -> int:
        return self._all("select count(*) from records where provider=?", (provider,))[0][0]

    def summary(self) -> dict[str, dict]:
        """Per provider and stage: task counts by status, records, last error."""
        out: dict[str, dict] = {}
        for p, st, s, n in self._all(
                "select provider, stage, status, count(*) from tasks group by 1,2,3"):
            d = out.setdefault(p, {}).setdefault(st, {"todo": 0, "done": 0, "failed": 0})
            d[s] = n
        for p, err in self._all(
                "select provider, error from tasks where error is not null order by id"):
            out.setdefault(p, {})["error"] = err
        for p, n in self._all("select provider, count(*) from records group by 1"):
            out.setdefault(p, {})["records"] = n
        return out

    def close(self) -> None:
        self.db.close()
