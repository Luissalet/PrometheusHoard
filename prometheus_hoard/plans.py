"""A model that loads or unloads at a time, or Sparks that turn into a workshop, also when this app restarts meanwhile.

A plan is a saved record that ``tick`` moves forward every few seconds. A step that cannot be done yet (a Spark that is off, memory still taken) is
tried again every minute for ``LATE_S``; after that the plan fails and the person is told. On Sparks that are a workshop the load goes through
``Workshop.close``, which warns, stops what is left there and checks that the model answers."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from . import APP_ID
from .errors import SparkError
from .hoard_link.atomic import read_json, write_json_atomic
from .workshop.core import clean_returns

log = logging.getLogger("prometheus.plans")

WORKING = ("unloading", "loading", "opening")
BEGIN = {"load": "loading", "unload": "unloading", "open": "opening"}
OPEN = ("scheduled", *WORKING)
RETRY_S = 60.0          # a step that cannot be done yet is tried again this often
LATE_S = 45 * 60.0      # and given up when it is this late
SHOW_FAILED_S = 24 * 3600.0
KEEP = 100
MAX_AHEAD_S = 366 * 86400.0


def parse_when(value: Any, now: float) -> float:
    """Seconds since 1970, «07:00» (the next one), «+90m» / «+2h» / «+1d», or an ISO date (local time when it carries no zone)."""
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        if text.startswith("+") and text[-1:].lower() in "mhd":
            return now + float(text[1:-1]) * {"m": 60, "h": 3600, "d": 86400}[text[-1].lower()]
        if len(text) <= 5 and ":" in text:
            hour, minute = text.split(":")
            today = datetime.fromtimestamp(now).replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
            return (today if today.timestamp() > now else today + timedelta(days=1)).timestamp()
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        raise SparkError("invalid", f"{text!r} is not a time.", hint="Use 07:00, +2h, 2026-12-24T07:00 or seconds since 1970.") from None


class Plans:
    def __init__(self, cluster: Any, recipes: Any, path: Any, *, workshop: Any = None, emit: Optional[Callable[[str, dict], None]] = None,
                 notifier: Optional[Callable[..., Any]] = None, clock: Callable[[], float] = time.time):
        self.cluster, self.recipes, self.path, self.workshop = cluster, recipes, path, workshop
        self.emit, self.notifier, self.clock = emit, notifier, clock
        self._lock = threading.RLock()
        self._ticking = threading.Lock()
        rows = (read_json(path, default={}) or {}).get("plans")
        self.rows: list[dict[str, Any]] = rows if isinstance(rows, list) else []

    # ------------------------------------------------------------------ records
    def _save(self) -> None:
        ended = [p for p in self.rows if p["state"] not in OPEN]
        drop = {p["id"] for p in ended[:-KEEP]}
        self.rows = [p for p in self.rows if p["id"] not in drop]
        write_json_atomic(self.path, {"plans": self.rows})

    def _row(self, plan_id: str) -> dict[str, Any]:
        for p in self.rows:
            if p["id"] == plan_id:
                return p
        raise SparkError("not_found", f"There is no plan {plan_id!r}.", hint="plans_list shows them.")

    def _set(self, plan_id: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            p = self._row(plan_id)
            before = p["state"]
            p.update(changes)
            p["updated"] = self.clock()
            self._save()
            p = dict(p)
        if p["state"] != before:
            self._emit(p)
        return p

    def _emit(self, p: dict[str, Any]) -> None:
        if self.emit:
            self.emit(f"plan.{p['state']}", {"id": p["id"], "kind": p["kind"], "recipe": p["recipe"], "nodes": p["nodes"], "at": p["at"]})

    def _title(self, recipe: str) -> str:
        try:
            return self.recipes.load(recipe)["title"] if recipe else ""
        except SparkError:
            return recipe

    def _names(self, p: dict[str, Any]) -> list[str]:
        return [self.cluster.nodes[n].conf["name"] if n in self.cluster.nodes else n for n in p["nodes"]]

    def view(self, p: dict[str, Any]) -> dict[str, Any]:
        names = self._names(p)
        return {**{k: v for k, v in p.items() if k not in ("begun", "op")}, "title": self._title(p["recipe"]) or ", ".join(names), "node_names": names, "uri": f"hoard://{APP_ID}/plan/{p['id']}"}

    def get(self, plan_id: str) -> dict[str, Any]:
        with self._lock:
            return self.view(dict(self._row(plan_id)))

    def list(self, *, ended: bool = False) -> list[dict[str, Any]]:
        """What failed and nobody has dismissed, then the open plans by time; with ``ended`` also the last ones that finished."""
        now = self.clock()
        with self._lock:
            rows = [dict(p) for p in self.rows]
        live = sorted((p for p in rows if p["state"] in OPEN), key=lambda p: p["at"])
        failed = [p for p in rows if p["state"] == "failed" and not p.get("seen") and now - p["updated"] < SHOW_FAILED_S]
        past = [p for p in reversed(rows) if p["state"] not in OPEN and p not in failed] if ended else []
        return [self.view(p) for p in [*failed, *live, *past]]

    # ------------------------------------------------------------------ asking for something
    def add(self, recipe: str, action: str, at: Any, *, stop_conflicts: bool = False, reason: str = "", by: str = "") -> dict[str, Any]:
        return self._add(action, recipe, list(self.recipes.load(recipe)["nodes"]), at, stop_conflicts=bool(stop_conflicts), reason=reason.strip()[:200], by=by.strip()[:60])

    def open_workshop(self, nodes: Optional[list[str]], at: Any, *, rest: str = "", returns: Optional[dict[str, Any]] = None, by: str = "") -> dict[str, Any]:
        """Sparks that turn into a workshop at a time. An hour in ``returns`` is the first one after it opens."""
        ids = self.workshop.plan("open", nodes, rest=rest)["nodes"]
        kept = [self.cluster.node(n).conf["name"] for n in ids if self.workshop.reserved(self.cluster.node(n))]
        if kept or not ids:
            raise SparkError("conflict", f"{', '.join(kept) or 'No Spark'} cannot be a workshop.", hint="workshop_plan says why.")
        if returns:
            now = self.clock()
            back = clean_returns(returns, max(now, parse_when(at, now)))
            if back["at"] and back["at"] <= parse_when(at, now):
                raise SparkError("invalid", "The model would come back before the workshop opens.")
        return self._add("open", "", ids, at, rest=rest, returns=returns, by=by.strip()[:60], reason="")

    def _add(self, kind: str, recipe: str, nodes: list[str], at: Any, **more: Any) -> dict[str, Any]:
        now = self.clock()
        when = max(now, parse_when(at, now))
        if when - now > MAX_AHEAD_S:
            raise SparkError("invalid", "That is more than a year away.")
        with self._lock:
            twin = next((p for p in self.rows if p["state"] == "scheduled" and p["kind"] == kind and p["recipe"] == recipe and (recipe or set(p["nodes"]) & set(nodes))), None)
            if twin is None:
                p = {"id": uuid.uuid4().hex[:10], "state": "scheduled", "kind": kind, "recipe": recipe, "nodes": nodes, "at": when, "created": now, "updated": now, "error": "", **more}
                self.rows.append(p)
                self._save()
        if twin is not None:      # asking again changes the plan instead of doing the same twice
            return self.view(self._change(twin["id"], at=when, nodes=nodes, **more))
        self._emit(p)
        self.kick()
        return self.view(p)

    def change(self, plan_id: str, *, at: Any = None, stop_conflicts: Optional[bool] = None) -> dict[str, Any]:
        now = self.clock()
        with self._lock:
            p = self._row(plan_id)
            if p["state"] != "scheduled":
                raise SparkError("conflict", "It has already begun." if p["state"] in WORKING else "It is over.")
            changes: dict[str, Any] = {} if at in (None, "") else {"at": max(now, parse_when(at, now))}
            if stop_conflicts is not None:
                changes["stop_conflicts"] = bool(stop_conflicts)
            return self.view(self._change(plan_id, **changes))

    def _change(self, plan_id: str, **changes: Any) -> dict[str, Any]:
        out = self._set(plan_id, **changes)
        self.kick()
        return out

    def cancel(self, plan_id: str) -> dict[str, Any]:
        """Forget a plan that has not begun, or clear one that failed."""
        with self._lock:
            p = self._row(plan_id)
            if p["state"] in WORKING:
                raise SparkError("busy", "It is already under way.", hint="deploy_stop unloads the model.")
            changes = {"scheduled": {"state": "cancelled", "ended": self.clock()}, "failed": {"seen": True}}.get(p["state"])
            return self.view(self._set(plan_id, **changes) if changes else dict(p))

    def retry(self, plan_id: str) -> dict[str, Any]:
        with self._lock:
            if self._row(plan_id)["state"] != "failed":
                raise SparkError("conflict", "It has not failed.")
            out = self._set(plan_id, state="scheduled", at=self.clock(), begun=0, retry_at=0, error="", ended=None)
        self.kick()
        return self.view(out)

    # ------------------------------------------------------------------ moving forward
    def kick(self) -> None:
        threading.Thread(target=self.tick, name="plans", daemon=True).start()

    def tick(self) -> None:
        if not self._ticking.acquire(blocking=False):
            return
        try:
            now = self.clock()
            with self._lock:
                due = [dict(p) for p in self.rows if p["state"] in WORKING or p["state"] == "scheduled" and p["at"] <= now]
            for p in due:
                if (p.get("retry_at") or 0) > now:
                    continue
                try:
                    if p["state"] == "scheduled":
                        p = self._set(p["id"], state=BEGIN[p["kind"]], begun=0, retry_at=0, error="")
                    {"load": self._load, "unload": self._unload, "open": self._open}[p["kind"]](p, now)
                except SparkError as exc:
                    self._not_yet(p["id"], exc.message, now)
                except Exception as exc:  # noqa: BLE001 - one broken plan must not stop the others
                    log.exception("plan %s", p["id"])
                    self._not_yet(p["id"], str(exc) or type(exc).__name__, now)
        finally:
            self._ticking.release()

    def _open(self, p: dict[str, Any], now: float) -> None:
        op = self.workshop.operation or {}
        if p.get("begun") and op.get("id") == p.get("op"):
            if op["state"] == "running":
                return
            if op["state"] in ("done", "cancelled"):
                self._set(p["id"], state=op["state"], ended=now, error="")
                return
            self._set(p["id"], begun=0)
            raise SparkError("remote_failed", (op.get("error") or {}).get("es") or "The workshop could not be opened.")
        if all(self.workshop.modes().get(n) == "workshop" for n in p["nodes"]):      # somebody opened it meanwhile
            if p.get("returns"):
                self.workshop.set_returns(p["returns"], p.get("by") or "")
            self._set(p["id"], state="done", ended=now, error="")
            return
        begun = self.workshop.open(p["nodes"], rest=p.get("rest") or "", returns=p.get("returns"), by=p.get("by") or "prometheus")
        self._set(p["id"], begun=now, op=begun.get("id"), error="", retry_at=0)

    def _unload(self, p: dict[str, Any], now: float) -> None:
        stored = self.recipes.state.get(p["recipe"]) or {}
        state = stored.get("state", "stopped")
        if p.get("begun"):
            if state == "stopped":
                self._set(p["id"], state="done", ended=now, error="")
                return
            if state == "stopping":
                return
            if state == "failed":
                self._set(p["id"], begun=0)
                raise SparkError("remote_failed", stored.get("message") or f"{self._title(p['recipe'])} did not stop.")
        self.recipes.stop(p["recipe"], wait=False)
        self._set(p["id"], begun=now)

    def _load(self, p: dict[str, Any], now: float) -> None:
        name = p["recipe"]
        view = next((d["state"] for d in self.recipes.deployments(check=True) if d["recipe"] == name), "stopped")
        if view == "running":
            self._set(p["id"], state="done", ended=now, error="")
            self._tell(p, f"{self._title(name)} ya responde", "", "normal")
            return
        stored = self.recipes.state.get(name) or {}
        look = self.workshop.outlook() if self.workshop is not None else {"modes": {}, "changing": False}
        if stored.get("state") == "starting" or p.get("begun") and look["changing"]:
            return
        if p.get("begun"):
            if view == "failed":
                self._set(p["id"], begun=0)
                raise SparkError("remote_failed", stored.get("message") or f"{self._title(name)} did not load.")
            if stored.get("state") == "stopped" and stored.get("operation") == "stop" and (stored.get("updated") or 0) > p["begun"]:
                self._set(p["id"], state="cancelled", ended=now, error="")       # someone unloaded it meanwhile: that is what they want now
                return
            if stored.get("state") == "unknown" and now - p["begun"] < self.recipes.load(name)["ready_timeout_s"]:
                return                                                           # this app restarted while the server was loading: give it its time
        if any(look["modes"].get(n) == "workshop" for n in p["nodes"]):
            self.workshop.close(recipe=name, by=p.get("by") or "prometheus", why="plan")
        else:
            self.recipes.start(name, stop_conflicts=bool(p.get("stop_conflicts")))
        self._set(p["id"], begun=now, error="", retry_at=0)

    def _not_yet(self, plan_id: str, why: str, now: float) -> None:
        p = self._set(plan_id, error=why[:400], retry_at=now + RETRY_S)
        if now - p["at"] < LATE_S:
            return
        p = self._set(plan_id, state="failed", ended=now)
        what = f"pasar {', '.join(self._names(p))} a taller" if p["kind"] == "open" else f"{'cargar' if p['kind'] == 'load' else 'descargar'} {self._title(p['recipe'])}"
        self._tell(p, f"No se ha podido {what}", p["error"], "high")

    def _tell(self, p: dict[str, Any], title: str, body: str, priority: str) -> None:
        if not self.notifier:
            return
        try:
            self.notifier(title, body, priority=priority, group="sparks-plan", dedupe_key=f"plan:{p['id']}:{priority}:{int(p['at'])}",
                          thing=f"hoard://{APP_ID}/plan/{p['id']}")
        except Exception as exc:  # noqa: BLE001 - a notification must never stop a plan
            log.warning("plans: notification failed: %s", exc)
