"""What each app and each of its functions spends of the model, by day, and what it was good for.

Machine time is shared out: a second in which four answers were being written counts a quarter for each, so a day never adds up to more than a
day. ``served`` says what became of a piece of work (what was kept of it and what was discarded) and it is put on the account of whoever spent
the model on it. The text of the calls is never written here."""

from __future__ import annotations

import logging
import queue
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger("prometheus.modelq")

KEEP_DAYS = 45
SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY, ticket TEXT, t REAL, day TEXT, app TEXT, task TEXT, cls TEXT, model TEXT, state TEXT,
  prompt INTEGER, cached INTEGER, out INTEGER, seconds REAL, waited REAL, ttft REAL, pauses INTEGER, shared INTEGER, work TEXT, client TEXT, why TEXT);
CREATE INDEX IF NOT EXISTS calls_t ON calls(t);
CREATE TABLE IF NOT EXISTS days (day TEXT, app TEXT, task TEXT, calls INTEGER DEFAULT 0, prompt INTEGER DEFAULT 0, cached INTEGER DEFAULT 0,
  out INTEGER DEFAULT 0, seconds REAL DEFAULT 0, waited REAL DEFAULT 0, cancelled INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, shared INTEGER DEFAULT 0,
  kept INTEGER DEFAULT 0, discarded INTEGER DEFAULT 0, last REAL DEFAULT 0, PRIMARY KEY (day, app, task));
CREATE TABLE IF NOT EXISTS works (work TEXT, app TEXT, task TEXT, day TEXT, tokens INTEGER DEFAULT 0, seconds REAL DEFAULT 0, kept INTEGER DEFAULT 0,
  discarded INTEGER DEFAULT 0, last REAL DEFAULT 0, PRIMARY KEY (work, app, task));
CREATE TABLE IF NOT EXISTS paces (app TEXT, task TEXT, pace TEXT, set_at REAL, set_by TEXT, PRIMARY KEY (app, task));
"""
SUMS = ("calls", "prompt", "cached", "out", "seconds", "waited", "cancelled", "failed", "shared", "kept", "discarded")


def day_of(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


class Ledger:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path, self.clock = Path(path), clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        self.paces: dict[tuple[str, str], str] = {(r["app"], r["task"]): r["pace"] for r in self._db.execute("SELECT * FROM paces")}
        self._todo: queue.SimpleQueue[Optional[Callable[[], None]]] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._write, name="prometheus-modelq-ledger", daemon=True)
        self._thread.start()

    def _write(self) -> None:
        while True:
            job = self._todo.get()
            if job is None:
                return
            try:
                with self._lock:
                    job()
            except Exception:  # noqa: BLE001 - the accounts never stop an answer
                log.exception("model ledger")

    def flush(self, timeout: float = 5.0) -> None:
        done = threading.Event()
        self._todo.put(done.set)
        done.wait(timeout)

    def close(self) -> None:
        self._todo.put(None)
        self._thread.join(timeout=5)
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ writing
    def note(self, row: dict[str, Any]) -> None:
        self._todo.put(lambda: self._note(row))

    def _note(self, r: dict[str, Any]) -> None:
        day = day_of(r["t"])
        self._db.execute("INSERT INTO calls (ticket,t,day,app,task,cls,model,state,prompt,cached,out,seconds,waited,ttft,pauses,shared,work,client,why) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (r["ticket"], r["t"], day, r["app"], r["task"], r["cls"], r.get("model") or "", r["state"], r.get("prompt") or 0, r.get("cached") or 0, r.get("out") or 0,
                          r.get("seconds") or 0.0, r.get("waited") or 0.0, r.get("ttft"), r.get("pauses") or 0, r.get("shared") or 0, r.get("work") or "", r.get("client") or "", r.get("why") or ""))
        add = {"calls": 1, "prompt": r.get("prompt") or 0, "cached": r.get("cached") or 0, "out": r.get("out") or 0, "seconds": r.get("seconds") or 0.0, "waited": r.get("waited") or 0.0,
               "cancelled": int(r["state"] == "cancelled"), "failed": int(r["state"] == "failed"), "shared": r.get("shared") or 0}
        self._add(day, r["app"], r["task"], add, r["t"])
        if r.get("work"):
            self._db.execute("INSERT INTO works (work,app,task,day,tokens,seconds,last) VALUES (?,?,?,?,?,?,?) ON CONFLICT(work,app,task) DO UPDATE SET "
                             "tokens=tokens+excluded.tokens, seconds=seconds+excluded.seconds, last=excluded.last",
                             (r["work"], r["app"], r["task"], day, (r.get("prompt") or 0) + (r.get("out") or 0), r.get("seconds") or 0.0, r["t"]))
        if int(r["t"]) % 50 == 0:
            self._db.execute("DELETE FROM calls WHERE t < ?", (r["t"] - KEEP_DAYS * 86400,))
            self._db.execute("DELETE FROM works WHERE last < ? OR (last < ? AND work LIKE 'r\\_%' ESCAPE '\\' AND kept = 0 AND discarded = 0)",
                             (r["t"] - 4 * KEEP_DAYS * 86400, r["t"] - 7 * 86400))       # a request of its own of which nothing was ever said

    def _add(self, day: str, app: str, task: str, add: dict[str, Any], t: Optional[float] = None) -> None:
        keys = list(add)
        self._db.execute(f"INSERT INTO days (day,app,task,{','.join(keys)},last) VALUES (?,?,?,{','.join('?' * len(keys))},?) ON CONFLICT(day,app,task) DO UPDATE SET "
                         + ",".join(f"{k}={k}+excluded.{k}" for k in keys) + (", last=excluded.last" if t else ""),
                         (day, app, task, *[add[k] for k in keys], t or 0.0))

    def served(self, work: str, kept: int = 0, discarded: int = 0) -> int:
        """What became of a piece of work, in all: saying it again replaces what was said before. Answers how many accounts it went to."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM works WHERE work=?", (work,)).fetchall()
            for r in rows:
                self._add(r["day"], r["app"], r["task"], {"kept": kept - r["kept"], "discarded": discarded - r["discarded"]})
            self._db.execute("UPDATE works SET kept=?, discarded=? WHERE work=?", (kept, discarded, work))
        return len(rows)

    # ------------------------------------------------------------------ paces
    def pace(self, app: str, task: str) -> str:
        return self.paces.get((app, task)) or self.paces.get((app, "")) or "normal"

    def set_pace(self, app: str, task: str, pace: str, by: str = "") -> None:
        with self._lock:
            if pace == "normal":
                self.paces.pop((app, task), None)
                self._db.execute("DELETE FROM paces WHERE app=? AND task=?", (app, task))
            else:
                self.paces[(app, task)] = pace
                self._db.execute("INSERT OR REPLACE INTO paces VALUES (?,?,?,?,?)", (app, task, pace, self.clock(), by))

    # ------------------------------------------------------------------ reading
    def spend(self, days: int = 1, app: str = "") -> dict[str, Any]:
        now = self.clock()
        since = day_of(now - (max(1, days) - 1) * 86400)
        with self._lock:
            sql = "SELECT app, task, " + ", ".join(f"SUM({k}) AS {k}" for k in SUMS) + ", MAX(last) AS last FROM days WHERE day>=?" + (" AND app=?" if app else "") + " GROUP BY app, task"
            rows = [dict(r) for r in self._db.execute(sql, (since, app) if app else (since,))]
            by_day = [dict(r) for r in self._db.execute("SELECT day, SUM(seconds) AS seconds, SUM(prompt+out) AS tokens, SUM(calls) AS calls FROM days WHERE day>=? GROUP BY day ORDER BY day",
                                                        (day_of(now - 29 * 86400),))]
        out = []
        for r in rows:
            out.append({"app": r["app"], "task": r["task"], "calls": r["calls"], "tokens_in": r["prompt"], "tokens_cached": r["cached"], "tokens_out": r["out"],
                        "seconds": round(r["seconds"] or 0, 1), "waited_s": round(r["waited"] or 0, 1), "cancelled": r["cancelled"], "failed": r["failed"],
                        "shared": r["shared"], "kept": r["kept"], "discarded": r["discarded"], "pace": self.pace(r["app"], r["task"]),
                        "app_pace": self.paces.get((r["app"], "")) or "normal", "last": r["last"] or None})
        seen = {(r["app"], r["task"]) for r in out}
        for (a, t), p in self.paces.items():                # what is held back does not disappear from the list because it no longer spends
            if (a, t) not in seen and not (t == "" and any(r["app"] == a for r in out)) and (not app or a == app):
                out.append({"app": a, "task": t, "calls": 0, "tokens_in": 0, "tokens_cached": 0, "tokens_out": 0, "seconds": 0.0, "waited_s": 0.0, "cancelled": 0,
                            "failed": 0, "shared": 0, "kept": 0, "discarded": 0, "pace": p, "app_pace": self.paces.get((a, "")) or "normal", "last": None})
        out.sort(key=lambda r: (-r["seconds"], r["app"], r["task"]))
        total = {k: sum(r[k] for r in out) for k in ("calls", "tokens_in", "tokens_cached", "tokens_out", "seconds", "waited_s", "kept", "discarded", "shared", "cancelled", "failed")}
        total["seconds"], total["waited_s"] = round(total["seconds"], 1), round(total["waited_s"], 1)
        return {"ok": True, "days": max(1, days), "since": since, "rows": out, "total": total, "by_day": by_day}

    def recent(self, limit: int = 50, app: str = "") -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT ticket,t,app,task,cls,state,prompt,cached,out,seconds,waited,ttft,pauses,shared,work,why FROM calls" + (" WHERE app=?" if app else "") + " ORDER BY id DESC LIMIT ?"
            return [dict(r) for r in self._db.execute(sql, (app, limit) if app else (limit,))]

    def waits(self, hours: float = 24.0) -> dict[str, Any]:
        """How long each class has waited, for whoever tunes the line."""
        with self._lock:
            rows = self._db.execute("SELECT cls, waited, ttft FROM calls WHERE t>=? AND state='done'", (self.clock() - hours * 3600,)).fetchall()
        out: dict[str, Any] = {}
        for cls in {r["cls"] for r in rows}:
            w = sorted(r["waited"] or 0.0 for r in rows if r["cls"] == cls)
            f = sorted(r["ttft"] for r in rows if r["cls"] == cls and r["ttft"] is not None)
            out[cls] = {"calls": len(w), "waited_p50": round(w[len(w) // 2], 2), "waited_p95": round(w[int(len(w) * 0.95)], 2),
                        "first_p50": round(f[len(f) // 2], 2) if f else None, "first_p95": round(f[int(len(f) * 0.95)], 2) if f else None}
        return out
