"""The workshop: what each Spark is for now (the language model, or free hands for agents and heavy work) and the way from one to the other.

A Spark is **measured**, never assumed: it holds the model when a deployment answers or is moving on it, and it is a workshop when it was
opened and its folder (``~/work``) is there. The processes that live in that folder are read from the Spark itself
(``remote/workshop.py``), so the page says what is really running, also when somebody started it by hand.

* ``open(nodes)``: says what is using the model, unloads it, prepares each Spark (``assets/provision.sh``, idempotent and with a
  version), and leaves the doorbell on the model's port: whoever asks for it is told when it comes back, and it is noted.
* ``close(nodes)``: warns whoever is working, waits the grace, stops what is left in the folder, gives the memory back, loads the same
  recipe there was and asks it a question. Only an answer ends the operation as done.
* It can come back by itself: at a time, when the work is over, or when somebody needs the model.

State in ``<data>/workshop.json``. One operation at a time; a return to the model interrupted by a restart of this app is taken up again,
because nobody may be there to press the button."""

from __future__ import annotations

import hashlib
import logging
import math
import posixpath
import socket
import statistics
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from ..errors import SparkError
from ..hoard_link.atomic import read_json, write_json_atomic
from ..jobs import q
from ..transport import REMOTE_DIR, run_script

log = logging.getLogger("prometheus.workshop")

ASSETS = Path(__file__).resolve().parent / "assets"
VERSION = "1"                       # of assets/provision.sh: a Spark prepared with another one is prepared again when it is opened
WATCHED_S, IDLE_LOOK_S = 5.0, 30.0  # how often the Sparks' folders are read while someone looks, and otherwise
QUIET_CPU = 25.0                    # percent of one core below which what runs in the folder counts as waiting, not working
RETRIES, RETRY_S = 3, 300.0         # a return that nobody is watching is tried again
HOLD_TTL_S = 900.0                  # a hold that is not renewed is let go
STEPS = {
    "unload": ("Descargar el modelo", "Unload the model"), "prepare": ("Preparar las máquinas", "Prepare the machines"),
    "bell": ("Avisar a quien pida el modelo", "Tell whoever asks for the model"), "rest": ("Cargar otra receta en el resto", "Load another recipe on the rest"),
    "warn": ("Avisar y esperar", "Warn and wait"), "stop": ("Parar lo que quede", "Stop what is left"),
    "free": ("Liberar memoria", "Free memory"), "load": ("Cargar el modelo", "Load the model"), "answer": ("Comprobar que contesta", "Check that it answers"),
    "also": ("Cargar lo demás que había", "Load the rest of what there was"),
}
DEFAULTS_S = {"unload": 45.0, "prepare": 12.0, "prepare_first": 300.0, "bell": 3.0, "stop": 10.0, "free": 12.0, "answer": 8.0}
TOOLS = ["bin/uv", "bin/uvx", "bin/rg", "bin/ffmpeg", "bin/ffprobe", "python", "node-v*", "bin/node", "bin/npm", "bin/npx", "bin/corepack", "browsers", "qa"]
QUESTION = "Responde solo con esta palabra: listo"


def text(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


class Stopped(Exception):
    """The person cancelled the operation."""


class Workshop:
    def __init__(self, cluster: Any, recipes: Any, jobs: Any, serving: Any, clients: Any, path: Path, *,
                 emit: Optional[Callable[[str, dict[str, Any]], None]] = None, notify: Optional[Callable[..., Any]] = None,
                 ask: Optional[Callable[[str, str, str], dict[str, Any]]] = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        self.cluster, self.recipes, self.jobs, self.serving, self.clients = cluster, recipes, jobs, serving, clients
        self.path, self.emit, self.notify, self.clock, self.sleep = Path(path), emit, notify, clock, sleep
        self.ask = ask or ask_model
        self.host = "" if ask else socket.gethostname()  # where this app runs (the invented cluster is nowhere)
        self.tasks: Any = None                          # set by Services: the heavy work queue lives beside this
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._closing = threading.Event()
        self._touched = 0.0
        self.seen: dict[str, dict[str, Any]] = {}       # last reading of each Spark's folder
        recipes.make_room = self._make_room
        raw = read_json(self.path, default={}) or {}
        self.data: dict[str, Any] = {"nodes": {}, "operation": None, "returns": None, "holds": {}, "times": {}, "history": [], "previous": "", "also": [], "rest": "", "demand": None, "capped": {},
                                     "bell": None, "quiet_since": None, "learned": {}}
        if isinstance(raw, dict):
            self.data.update({k: v for k, v in raw.items() if k in self.data})
        self._resume = None
        op = self.data["operation"]
        if op and op.get("state") == "running":
            op.update(state="interrupted", ended=self.clock(), error=text("La app se reinició a mitad", "The app was restarted halfway"))
            if op["kind"] == "close":
                self._resume = {"nodes": op["nodes"], "recipe": op.get("recipe") or "", "grace_s": 0.0, "by": op.get("by") or "", "why": "resume"}

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._loop and self._loop.is_alive():
            return
        self._closing.clear()
        self._loop = threading.Thread(target=self._run, name="prometheus-workshop", daemon=True)
        self._loop.start()

    def close_app(self) -> None:
        self._closing.set()
        if self._loop:
            self._loop.join(timeout=3)

    def _run(self) -> None:
        self._closing.wait(8.0)                         # let the poller see the Sparks first
        while not self._closing.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the watch must survive anything
                log.exception("workshop")
            self._closing.wait(2.0)

    def _save(self) -> None:
        with self._lock:
            write_json_atomic(self.path, self.data)

    def _tell(self, kind: str, data: dict[str, Any]) -> None:
        if self.emit:
            self.emit(f"workshop.{kind}", data)

    def _push(self, title: str, body: str, *, priority: str = "normal", key: str = "") -> None:
        if self.notify:
            try:
                self.notify(title, body, priority=priority, group="sparks-workshop", dedupe_key=key or title)
            except Exception:  # noqa: BLE001 - the hub may be closed
                log.debug("workshop notice not delivered", exc_info=True)

    @property
    def root(self) -> str:
        return self.cluster.settings["workshop_dir"]

    def helper(self, node_id: str, op: str, timeout: float = 40.0, **args: Any) -> dict[str, Any]:
        node = self.cluster.node(node_id)
        return run_script(node.transport, "workshop", {"op": op, "root": self.root, "remote_dir": self.cluster.settings["remote_dir"], **args}, timeout=timeout)

    # ------------------------------------------------------------------ measuring
    def touch(self) -> None:
        self._touched = time.monotonic()

    def look(self, node_ids: Optional[list[str]] = None) -> None:
        """Read the workshop folder of the Sparks, all at once."""
        nodes = [n for n in self.cluster.enabled() if n.online and (not node_ids or n.id in node_ids)]

        def one(node: Any) -> None:
            try:
                self.seen[node.id] = {**self.helper(node.id, "look"), "read": self.clock(), "error": ""}
            except SparkError as exc:
                self.seen[node.id] = {**self.seen.get(node.id, {}), "error": exc.message}

        threads = [threading.Thread(target=one, args=(n,), daemon=True) for n in nodes]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=45)

    def deployments(self) -> list[dict[str, Any]]:
        return self.recipes.deployments(check=True)

    def _holding(self, deps: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Spark -> the deployment that takes it (a small server that shares its Spark takes none)."""
        out: dict[str, dict[str, Any]] = {}
        order = {"running": 0, "stopping": 1, "starting": 2}
        for d in sorted((d for d in deps if d["state"] in order and not d.get("coexist")), key=lambda d: order[d["state"]]):
            for n in d["nodes"]:
                out.setdefault(n, d)
        for x in self.recipes.detected(deps):
            if self._started_here(x):
                continue
            for n in x["nodes"]:
                out.setdefault(n, {"recipe": x["recipe"], "title": x["title"], "state": "running" if x["up"] else "starting", "head": x["node"],
                                   "nodes": x["nodes"], "base_url": x["base_url"], "foreign": True, "kind": "chat"})
        return out

    def _started_here(self, server: dict[str, Any]) -> bool:
        """A model server that somebody runs inside a workshop is work of that workshop, not the model of the house."""
        n, op = server["node"], self.operation
        opening = bool(op and op["state"] == "running" and op["kind"] == "open" and n in op["nodes"])
        return opening or bool(self.data["nodes"].get(n, {}).get("open")) or any(server["port"] in (u.get("ports") or []) for u in (self.seen.get(n) or {}).get("uses") or [])

    def mode(self, node: Any, holder: Optional[dict[str, Any]]) -> str:
        op = self.operation
        if not node.online:
            return "offline"
        busy = op and op["state"] == "running" and node.id in op["nodes"]
        if holder:
            return {"running": "model", "starting": "loading", "stopping": "unloading"}[holder["state"]]
        if busy:
            return "preparing" if op["kind"] == "open" else "closing"
        return "workshop" if self.data["nodes"].get(node.id, {}).get("open") else "free"

    @property
    def operation(self) -> Optional[dict[str, Any]]:
        return self.data["operation"]

    def model_uses(self, recipe: str, *, recent_s: float = 600.0) -> dict[str, Any]:
        """Who is using that server: requests being answered now and who asked in the last minutes, from the server itself."""
        self.serving.snapshot(recipe, series=False)      # wakes the sampler: what comes next is of seconds ago
        gauge = self.serving.live(recipe) or {}
        out: dict[str, Any] = {"running": gauge.get("running") if gauge.get("fresh") else None,
                               "waiting": gauge.get("waiting") if gauge.get("fresh") else None, "who": [], "last": None}
        try:
            view = self.clients.snapshot(recipe).get(recipe) or {}
        except Exception:  # noqa: BLE001 - the access log is a courtesy
            log.debug("clients", exc_info=True)
            view = {}
        now = self.clock()
        programs = list(dict.fromkeys(p["label"] for p in (view.get("this_pc") or {}).get("processes") or [] if p.get("label")))
        for c in view.get("clients") or []:
            if not c.get("last") or now - c["last"] > recent_s or c.get("activity") == "polling":
                continue
            row = {"name": c["label"], "ip": c["ip"], "last": c["last"], "requests": c.get("requests_1h") or 0}
            if c.get("role") == "this_pc":
                row["programs"] = programs[:6]
            out["who"].append(row)
            out["last"] = max(out["last"] or 0, c["last"])
        out["who"].sort(key=lambda r: -r["last"])
        return out

    def _load_s(self, recipe: str) -> tuple[Optional[float], str]:
        """How long loading that recipe takes: what it took the last times, from here or from anywhere, else what its author wrote (``load_s``)."""
        times = self.data["times"].get(f"load:{recipe}") or []
        if times:
            return round(statistics.median(times[-5:]), 1), "measured"
        last = self.recipes.state.get(recipe) or {}
        took = (last.get("ready_at") or 0) - (last.get("started") or 0)
        if last.get("started") and 0 < took < 7200:
            return round(took, 1), "measured"
        raw = read_json(self.recipes.folder / recipe / "recipe.json", default=None) if recipe else None
        value = raw.get("load_s") if isinstance(raw, dict) else None
        return (float(value), "recipe") if isinstance(value, (int, float)) and value > 0 else (None, "")

    def _expected(self, step: str, recipe: str = "", grace: float = 0.0, nodes: Optional[list[str]] = None) -> Optional[float]:
        if step == "warn":
            return grace
        if step in ("load", "rest"):
            return self._load_s(recipe)[0]
        if step == "prepare":
            step = self._prepare_key(nodes or [])
        times = self.data["times"].get(step) or []
        return round(statistics.median(times[-5:]), 1) if times else DEFAULTS_S.get(step)

    def _prepare_key(self, nodes: list[str]) -> str:
        """The first time everything is downloaded; afterwards it only looks."""
        ready = all((self.seen.get(n) or {}).get("exists") and ((self.seen.get(n) or {}).get("state") or {}).get("version") == VERSION for n in nodes)
        return "prepare" if ready else "prepare_first"

    def _remember_time(self, key: str, seconds: float) -> None:
        with self._lock:
            row = self.data["times"].setdefault(key, [])
            row.append(round(seconds, 1))
            del row[:-10]

    # ------------------------------------------------------------------ holds: whoever works here says so
    def hold(self, key: str, *, node: str, who: str, what: str = "", until: Optional[float] = None, ttl_s: float = HOLD_TTL_S, kind: str = "agent",
             progress: Optional[float] = None, url: str = "") -> dict[str, Any]:
        node_id = self.cluster.node(node).id
        if kind == "agent" and key not in self.data["holds"] and len(self.agents(node_id)) >= self.cluster.settings["workshop_agents_max"]:
            room = [n.conf["name"] for n in self.cluster.enabled() if self.data["nodes"].get(n.id, {}).get("open") and len(self.agents(n.id)) < self.cluster.settings["workshop_agents_max"]]
            raise SparkError("busy", f"{self.cluster.node(node).conf['name']} already has {self.cluster.settings['workshop_agents_max']} agents.",
                             hint=f"There is room on {', '.join(room)}." if room else "Wait until one ends.", room=room)
        with self._lock:
            old = self.data["holds"].get(key) or {}
            row = {"key": key, "node": node_id, "who": who[:80], "what": what[:300], "kind": kind, "since": old.get("since") or self.clock(),
                   "until": until, "seen": self.clock(), "ttl_s": max(60.0, ttl_s), "progress": progress, "url": url[:500]}
            self.data["holds"][key] = row
            self._save()
        return dict(row)

    def agents(self, node_id: str) -> list[dict[str, Any]]:
        return [h for h in self.holds(node_id) if h["kind"] == "agent"]

    def let_go(self, key: str) -> bool:
        with self._lock:
            found = self.data["holds"].pop(key, None) is not None
            if found:
                self._save()
        return found

    def holds(self, node_id: str = "") -> list[dict[str, Any]]:
        now = self.clock()
        with self._lock:
            old = [k for k, h in self.data["holds"].items() if now - h["seen"] > h["ttl_s"]]
            for k in old:
                self.data["holds"].pop(k)
            return [dict(h) for h in self.data["holds"].values() if not node_id or h["node"] == node_id]

    # ------------------------------------------------------------------ the page
    def _doing(self, node_id: str) -> list[dict[str, Any]]:
        """What a Spark is doing in its workshop, in one line each: agents that said so, heavy tasks, and what the processes tell."""
        seen = self.seen.get(node_id) or {}
        uses = {(u["kind"], u["name"]): u for u in seen.get("uses") or []}
        out: list[dict[str, Any]] = []
        used: set[tuple[str, str]] = set()

        def figures(u: Optional[dict[str, Any]]) -> dict[str, Any]:
            return {"cpu": u["cpu"], "rss": u["rss"], "gpu_mb": u["gpu_mb"], "ports": u["ports"], "processes": u["processes"], "commands": u["commands"]} if u else {}

        for h in self.holds(node_id):
            u = uses.get(("copy", h["key"]))
            if u:
                used.add(("copy", h["key"]))
            out.append({"kind": h["kind"], "name": h["who"], "what": h["what"], "since": h["since"], "progress": h["progress"], "url": h["url"], **figures(u)})
        for t in (self.tasks.running(node_id) if self.tasks else []):
            u = uses.get(("task", t["id"]))
            used.add(("task", t["id"]))
            out.append({"kind": "task", "name": t["title"], "what": t.get("step") or t["kind_name"], "since": t.get("started"), "progress": t.get("progress"),
                        "id": t["id"], **self.tasks.about(node_id, t["title"]), **figures(u)})
        op = self.operation
        preparing = bool(op and op["state"] == "running" and op["kind"] == "open" and node_id in op["nodes"])
        for key, u in uses.items():
            ended = self.tasks.tasks.get(u["name"]) if self.tasks and u["kind"] == "task" and key not in used else None
            if ended:                                    # over, or about to begin, since the processes were read; only what it left behind is told
                if (ended["finished"] or self.clock()) + 5 > (seen.get("read") or 0):
                    continue
                u = {**u, "name": ended["title"]}
            if key not in used and not (preparing and u["kind"] == "other"):     # its own preparation is told by the operation
                out.append({"kind": u["kind"], "name": u["name"], "what": (u["commands"] or [""])[0], "since": u["started"], "progress": None, **figures(u)})
        return out

    def at_work(self, node_id: str) -> list[dict[str, Any]]:
        """Of what a Spark is doing, what would be cut: whoever said so, tasks, and what takes a core or the GPU. The rest waits for somebody."""
        return [d for d in self._doing(node_id) if d["kind"] in ("agent", "task") or (d.get("cpu") or 0) >= QUIET_CPU or (d.get("gpu_mb") or 0) > 0]

    def status(self) -> dict[str, Any]:
        self.touch()
        self.cluster.touch()
        if self._loop is None:
            self.look()
        deps = self.deployments()
        holder = self._holding(deps)
        sparks = []
        for node in self.cluster.nodes.values():
            h = holder.get(node.id)
            mode = self.mode(node, h)
            m = node.metrics or {}
            mem, gpu, seen = m.get("memory") or {}, m.get("gpu") or {}, self.seen.get(node.id) or {}
            state = seen.get("state") or {}
            row: dict[str, Any] = {
                "id": node.id, "name": node.conf["name"], "online": node.online, "mode": mode, "error": node.error,
                "since": self.data["nodes"].get(node.id, {}).get("since") if mode == "workshop" else None,
                "memory": {"used": mem.get("used"), "total": mem.get("total"), "available": mem.get("available")},
                "cpu": (m.get("cpu") or {}).get("percent"), "cores": (m.get("cpu") or {}).get("cores"), "gpu": gpu.get("util"), "temp_c": gpu.get("temp_c"), "power_w": gpu.get("power_w"),
                "model": {"recipe": h["recipe"], "title": h["title"], "role": "head" if h.get("head") == node.id else "worker"} if h else None,
                "reserved": self.reserved(node), "agents": len(self.agents(node.id)), "working": len(self.at_work(node.id)), "guard": self._guard_view(seen),
                "doing": self._doing(node.id), "copies": len(seen.get("copies") or []), "disk": seen.get("disk"),
                "ready": {"there": bool(seen.get("exists")), "version": state.get("version") or "", "current": state.get("version") == VERSION,
                          "tools": state.get("tools") or {}} if seen else None,
                "read": seen.get("read"),
            }
            if self.tasks:
                row["work"] = self.tasks.rhythm(node.id, row["since"])
                row["work"]["late"] = row["work"]["late"] and not row["working"]      # an agent or a program at work there is somebody
            sparks.append(row)
        modes = {s["mode"] for s in sparks if s["mode"] != "offline"}
        op = self._operation_view()
        overall = "changing" if op and op["state"] == "running" else modes.pop() if len(modes) == 1 else "mixed" if modes else "offline"
        target = self.return_recipe()
        load_s, source = self._load_s(target)
        out = {
            "ok": True, "now": self.clock(), "mode": overall, "sparks": sparks, "operation": op, "returns": self._returns_view(),
            "model": self._model_view(deps, holder, target, load_s, source), "holds": self.holds(), "demand": self.data["demand"],
            "limits": {"agents": self.cluster.settings["workshop_agents_max"], "cores": self.cluster.settings["workshop_cores"], "cores_gpu": self.cluster.settings["workshop_cores_gpu"],
                       "cut_c": self.cluster.settings["workshop_cut_c"]},
            "recipes": self._recipe_choices(deps), "history": self.data["history"][-12:][::-1], "version": VERSION,
        }
        if self.tasks:
            out["tasks"] = self.tasks.overview()
        return out

    @staticmethod
    def _guard_view(seen: dict[str, Any]) -> Optional[dict[str, Any]]:
        g = seen.get("guard") or {}
        return {**{k: g.get(k) for k in ("level", "cores", "of", "gpu_c", "board_c", "gpu_busy", "cuts", "last_cut")}, "paused": len(g.get("paused") or [])} if g.get("up") else None

    def _model_view(self, deps: list[dict[str, Any]], holder: dict[str, dict[str, Any]], target: str, load_s: Optional[float], source: str) -> dict[str, Any]:
        d = next((d for d in deps if d["recipe"] == target), None)
        out = {"recipe": target, "title": (d or {}).get("title") or target, "state": (d or {}).get("state") or ("missing" if target else "none"), "nodes": (d or {}).get("nodes") or [],
               "load_s": load_s, "load_from": source, "loaded": sorted({h["recipe"] for h in holder.values() if h["state"] == "running"})}
        if d and d["state"] == "running":
            out["uses"] = self.model_uses(target)
            out["base_url"] = d["base_url"]
        return out

    def _recipe_choices(self, deps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"recipe": d["recipe"], "title": d["title"], "nodes": d["nodes"], "kind": d["kind"], "memory_gb": d["memory_gb"], "state": d["state"]}
                for d in deps if not d.get("coexist")]

    def _operation_view(self) -> Optional[dict[str, Any]]:
        op = self.operation
        if not op:
            return None
        out = {k: v for k, v in op.items() if k != "log"}
        now = self.clock()
        if op["state"] == "running":
            left, known, total, done = 0.0, True, 0.0, 0.0
            for s in op["steps"]:
                expected = s.get("expected")
                if s["state"] == "done":
                    total += s.get("seconds") or 0
                    done += s.get("seconds") or 0
                elif expected is None:
                    known = False
                else:
                    gone = now - s["started"] if s["state"] == "running" and s.get("started") else 0.0
                    if gone > expected * 1.5 + 10:      # it takes longer than ever: there is no honest estimate any more
                        known = False
                    ratio = gone / expected if expected > 0 else 1.0
                    total += expected
                    done += expected * (ratio if ratio < 0.8 else 1 - 0.2 * math.exp(-(ratio - 0.8) * 2))      # late, it goes on slower but never back
                    left += max(expected - gone, 0.0 if gone < expected else 5.0)
            out["left_s"] = round(left) if known else None
            out["progress"] = round(min(0.99, done / total), 3) if total else None
            out["elapsed_s"] = round(now - op["started"], 1)
        out["log"] = op.get("log", [])[-30:]
        return out

    def _returns_view(self) -> Optional[dict[str, Any]]:
        r = self.data["returns"]
        if not r:
            return None
        load, _ = self._load_s(self.return_recipe())
        return {**r, "ready_at": round(r["at"] + (r.get("grace_s") or 0) + load + 30) if r.get("at") and load else None}

    def return_recipe(self) -> str:
        """The recipe a return loads: the one there was, else the one there is, else the default chat recipe, else the last one loaded."""
        names = [r["name"] for r in self.recipes.list() if "invalid" not in r and not r.get("coexist")]
        state = self.recipes.state
        loaded = [n for n in names if (state.get(n) or {}).get("state") in ("running", "starting")]
        last = sorted((n for n in names if (state.get(n) or {}).get("started")), key=lambda n: -state[n]["started"])
        for name in ((self.data["returns"] or {}).get("recipe"), self.data["previous"], *loaded, self.cluster.settings["default_endpoint"], *last):
            if name in names:
                return name
        return names[0] if len(names) == 1 else ""

    # ------------------------------------------------------------------ plans: said before doing
    def reserved(self, node: Any) -> Optional[dict[str, str]]:
        """Why a Spark is never a workshop, or None. The one that carries the house's own services does not take heavy work."""
        wanted = [str(x).strip().lower() for x in self.cluster.settings["workshop_reserved"] or []]
        if node.id.lower() in wanted or node.conf["name"].lower() in wanted:
            return text("reservada", "reserved")
        if "auto" in wanted and self.host and (node.metrics or {}).get("hostname") == self.host:
            return text("lleva Prometheus y los servicios de la casa", "carries Prometheus and the services of the house")
        return None

    def _nodes(self, nodes: Optional[list[str]]) -> list[str]:
        ids = [self.cluster.node(n).id for n in nodes] if nodes else [n.id for n in self.cluster.enabled() if not self.reserved(n)]
        return list(dict.fromkeys(ids))

    def plan(self, action: str, nodes: Optional[list[str]] = None, *, recipe: str = "", rest: str = "", grace_s: Optional[float] = None, only: bool = False) -> dict[str, Any]:
        """What opening or closing would do, without doing it: what is in use, what stops, what is loaded and how long it takes."""
        if action not in ("open", "close", "leave"):
            raise SparkError("invalid", "action is open, close or leave.")
        deps = self.deployments()
        holder = self._holding(deps)
        ids = self._nodes(nodes)
        if action == "leave":
            ids = [n for n in ids if self.data["nodes"].get(n, {}).get("open")]
            if not ids:
                raise SparkError("invalid", "None of those Sparks is a workshop.", hint="workshop_status says what each one is for now.")
        out: dict[str, Any] = {"action": action, "nodes": ids, "names": {n: self.cluster.node(n).conf["name"] for n in ids}, "warnings": [], "blockers": []}
        offline = [out["names"][n] for n in ids if not self.cluster.node(n).online]
        if offline:
            out["blockers"].append(text(f"{', '.join(offline)} no contesta", f"{', '.join(offline)} does not answer"))
        if action == "open":
            for n in ids:
                why = self.reserved(self.cluster.node(n))
                if why:
                    out["blockers"].append({k: f"{out['names'][n]}: {why[k]}" for k in why})
            if any(n not in self.seen for n in ids):
                self.look(ids)
            affected = {h["recipe"]: h for n, h in holder.items() if n in ids}
            out["unloads"] = []
            for name, h in affected.items():
                if h.get("foreign"):
                    out["blockers"].append(text(f"{h['title']} se arrancó por otra vía y hay que pararlo donde se arrancó", f"{h['title']} was started elsewhere and has to be stopped there"))
                    continue
                uses = self.model_uses(name)
                others = [n for n in h["nodes"] if n not in ids]
                out["unloads"].append({"recipe": name, "title": h["title"], "uses": uses, "also": others, "also_names": [self.cluster.node(n).conf["name"] for n in others]})
                if others and not rest:
                    names = ", ".join(self.cluster.node(n).conf["name"] for n in others)
                    out["warnings"].append(text(f"{names} se queda sin modelo: esa receta usa las {len(h['nodes'])} máquinas", f"{names} is left without a model: that recipe uses all {len(h['nodes'])} machines"))
                if uses["running"] or uses["waiting"]:
                    out["warnings"].append(text(f"El modelo está contestando ahora {int(uses['running'] or 0)} peticiones ({int(uses['waiting'] or 0)} en cola): se cortan",
                                                f"The model is answering {int(uses['running'] or 0)} requests now ({int(uses['waiting'] or 0)} queued): they are cut"))
                for w in uses["who"][:4]:
                    ago = max(0, int(self.clock() - w["last"]))
                    label = w["name"] + (f" ({', '.join(w['programs'])})" if w.get("programs") else "")
                    if ago < 120:
                        out["warnings"].append(text(f"{label} lo ha usado hace {ago} s", f"{label} used it {ago} s ago"))
            left = [n.id for n in self.cluster.enabled() if n.id not in ids]
            if rest:
                r = self.recipes.load(rest)
                bad = [n for n in r["nodes"] if n in ids]
                if bad:
                    out["blockers"].append(text(f"{r['title']} usa {', '.join(bad)}, que pasan a taller", f"{r['title']} uses {', '.join(bad)}, which become a workshop"))
                out["rest"] = {"recipe": rest, "title": r["title"], "nodes": r["nodes"]}
            out["rest_choices"] = [r for r in self._recipe_choices(deps) if r["nodes"] and set(r["nodes"]) <= set(left)]
            steps = (["unload"] if out["unloads"] else []) + (["rest"] if rest else []) + ["prepare"] + (["bell"] if self._bell_place(out["unloads"], rest) else [])
            seconds = [self._expected(s, rest, nodes=ids) for s in steps]
        elif action == "leave":
            out["unloads"], grace = [], self._stops(out, ids, grace_s)
            steps = (["warn"] if grace else []) + ["stop"]
            seconds = [self._expected(s, "", grace) for s in steps]
        else:
            name = recipe or self.return_recipe()
            if not name:
                raise SparkError("not_found", "There is no recipe to load.", hint="Choose one of recipes_list, or set default_endpoint in Settings.")
            r = self.recipes.load(name)
            out["also"] = self._also(name)
            ids = out["nodes"] = [*r["nodes"], *([] if only else [n for x in out["also"] for n in x["nodes"]])]
            out["unloads"] = [{"recipe": h["recipe"], "title": h["title"]} for h in {h["recipe"]: h for n, h in holder.items() if n in ids and h["recipe"] == self.data["rest"] != name}.values()]
            out["names"] = {n: self.cluster.node(n).conf["name"] for n in ids}
            offline = [out["names"][n] for n in ids if not self.cluster.node(n).online]
            out["blockers"] = [text(f"{', '.join(offline)} no contesta", f"{', '.join(offline)} does not answer")] if offline else []
            out.update(recipe=name, title=r["title"])
            grace = self._stops(out, ids, grace_s)
            steps = (["warn"] if grace else []) + ["stop", "free", "load", "answer"]
            seconds = [self._expected(s, name, grace) for s in steps]
            if out["also"] and not only:
                each = [self._load_s(x["recipe"])[0] for x in out["also"]]
                steps, seconds = [*steps, "also"], [*seconds, None if None in each else sum(each)]
            out["load_s"], out["load_from"] = self._load_s(name)
        out["steps"] = [{"id": s, "name": text(*STEPS[s]), "expected": e} for s, e in zip(steps, seconds)]
        out["seconds"] = round(sum(s or 0 for s in seconds)) if None not in seconds else None
        return out

    def _stops(self, out: dict[str, Any], ids: list[str], grace_s: Optional[float]) -> float:
        """Written in the plan: what is running on those Sparks and would be stopped. Returns the seconds of warning."""
        out["stops"] = []
        old = [n for n in ids if self.cluster.node(n).online and self.clock() - ((self.seen.get(n) or {}).get("read") or 0) > 20]
        if old:                                          # what stops is said from the machine, also on one that nobody opened from here
            self.look(old)
        for n in ids:
            rows = self.at_work(n)
            quiet = len(self._doing(n)) - len(rows)
            if rows or quiet:
                out["stops"].append({"node": n, "name": out["names"][n], "working": rows, "quiet": quiet})
        busy = sum(len(s["working"]) for s in out["stops"])
        grace = out["grace_s"] = self._grace(grace_s, busy)
        if busy:
            out["warnings"].append(text(f"{busy} {'cosa sigue' if busy == 1 else 'cosas siguen'} en marcha: se avisa y se {'para' if busy == 1 else 'paran'} a los {int(grace)} s",
                                        f"{busy} {'thing is' if busy == 1 else 'things are'} still running: warned, and stopped after {int(grace)} s"))
        return grace

    @staticmethod
    def _grace(asked: Optional[float], busy: int) -> float:
        return float(max(0.0, min(asked, 3600.0))) if asked is not None else (120.0 if busy else 0.0)

    # ------------------------------------------------------------------ doing it
    def _begin(self, kind: str, nodes: list[str], steps: list[dict[str, Any]], work: Callable[[], None], **extra: Any) -> dict[str, Any]:
        with self._lock:
            if self.operation and self.operation["state"] == "running":
                raise SparkError("busy", "The workshop is already changing.", hint="workshop_status shows how it goes; workshop_cancel stops it.")
            self._cancel.clear()
            op = {"id": uuid.uuid4().hex[:12], "kind": kind, "nodes": nodes, "names": [self.cluster.node(n).conf["name"] for n in nodes], "state": "running",
                  "started": self.clock(), "ended": None, "error": None, "log": [],
                  "steps": [{**s, "state": "pending", "started": None, "seconds": None, "detail": None} for s in steps], **extra}
            self.data["operation"] = op
            self._save()

        def run() -> None:
            try:
                work()
                self._end("done")
            except Stopped:
                self._end("cancelled")
            except SparkError as exc:
                self._end("failed", exc.message + (f" — {exc.hint}" if exc.hint else ""))
            except Exception as exc:  # noqa: BLE001 - the worker reports, never dies silently
                log.exception("workshop %s", kind)
                self._end("failed", f"{type(exc).__name__}: {exc}")

        self._thread = threading.Thread(target=run, name=f"workshop-{kind}", daemon=True)
        self._thread.start()
        self._tell("changing", {"operation": kind, "nodes": nodes})
        return self._operation_view() or {}

    def _end(self, state: str, error: str = "") -> None:
        with self._lock:
            op = self.operation
            if not op:
                return
            for s in op["steps"]:
                if s["state"] == "running":
                    s.update(state="failed" if state == "failed" else state, seconds=round(self.clock() - s["started"], 1))
            op.update(state=state, ended=self.clock(), error=text(error, error) if error else op.get("error"))
            self.data["history"].append({k: op.get(k) for k in ("id", "kind", "names", "started", "ended", "state", "recipe", "by", "why", "answer")}
                                        | {"error": op["error"], "seconds": round(op["ended"] - op["started"], 1)})
            del self.data["history"][:-50]
            self._save()
        self.look(op["nodes"])
        self._tell("changed", {"operation": op["kind"], "state": state, "nodes": op["nodes"], "error": error})

    def _note(self, line: str) -> None:
        with self._lock:
            if self.operation:
                self.operation["log"] = (self.operation["log"] + [f"{time.strftime('%H:%M:%S')} {line}"])[-200:]

    def _step(self, step: str, detail: Optional[dict[str, str]] = None, *, done: bool = False, expected: Optional[float] = None) -> None:
        with self._lock:
            row = next((s for s in self.operation["steps"] if s["id"] == step), None) if self.operation else None
            if row is None:
                return
            if row["state"] == "pending":
                row.update(state="running", started=self.clock())
                self._note(row["name"]["es"])
            if expected is not None:
                row["expected"] = expected
            if detail is not None:
                row["detail"] = detail
            if done:
                row.update(state="done", seconds=round(self.clock() - row["started"], 1))
            self._save()

    def _check_cancel(self) -> None:
        if self._cancel.is_set() or self._closing.is_set():
            raise Stopped()

    def cancel(self) -> dict[str, Any]:
        op = self.operation
        if not op or op["state"] != "running":
            raise SparkError("invalid", "Nothing is changing now.")
        self._cancel.set()
        return {"ok": True, "operation": op["id"]}

    def wait(self, timeout: float = 3600.0) -> dict[str, Any]:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self._operation_view() or {}

    def open(self, nodes: Optional[list[str]] = None, *, rest: str = "", returns: Optional[dict[str, Any]] = None, by: str = "",
             expected: Optional[list[str]] = None) -> dict[str, Any]:
        """Turn Sparks into a workshop. ``expected``: the recipes the person agreed to unload (a different list now stops it)."""
        plan = self.plan("open", nodes, rest=rest)
        if plan["blockers"]:
            raise SparkError("conflict", plan["blockers"][0]["en"], plan=plan)
        unloads = [u["recipe"] for u in plan["unloads"]]
        if expected is not None and set(expected) != set(unloads):
            raise SparkError("conflict", "What is loaded has changed. Look at the plan again.", plan=plan, changed=True)
        wanted = clean_returns(returns, self.clock()) if returns else None
        ids = plan["nodes"]
        if "workshop" not in self.modes().values():         # a new workshop: what an older one unloaded is no business of this one
            self.data.update(previous="", also=[], rest="")

        def work() -> None:
            self.data["demand"] = None                  # who asks from now on, also while it is being unloaded, is somebody left without it
            deps = {d["recipe"]: d for d in self.deployments()}
            for name in unloads:
                self._step("unload", text(f"Descargando {deps[name]['title']}", f"Unloading {deps[name]['title']}"))
                with self._lock:
                    self._remember_loaded(name)
                    self._save()
                started = self.clock()
                self.recipes.stop(name, wait=True)
                state = self.recipes.state.get(name, {})
                if state.get("state") != "stopped":
                    raise SparkError("remote_failed", state.get("message") or f"{name} did not stop.")
                self._remember_time("unload", self.clock() - started)
            if unloads:
                for n in {n for u in unloads for n in deps[u]["nodes"]}:
                    self.cluster.probe(self.cluster.node(n))        # what was serving there is gone: the next load must not see it
                self._step("unload", text("Descargado", "Unloaded"), done=True)
            if rest:
                self.data["rest"] = rest
                self._load(rest, "rest")
            self._check_cancel()
            self._prepare(ids)
            with self._lock:
                for n in ids:
                    self.data["nodes"][n] = {"open": True, "since": self.clock(), "by": by}
                if wanted:
                    self.data["returns"] = {**wanted, "set": self.clock(), "by": by}
                self._save()
            bell = self._bell_place(plan["unloads"], rest)
            if bell:
                self._step("bell")
                self._ring(*bell)
                self._step("bell", done=True)
            self._tell("opened", {"nodes": ids, "names": [plan["names"][n] for n in ids], "unloaded": unloads})

        return self._begin("open", ids, plan["steps"], work, by=by, unloads=unloads, rest=rest)

    def _remember_loaded(self, name: str) -> None:
        """What a workshop unloads comes back with it: the model that takes more Sparks first, then those that fit beside it."""
        if name == self.data["rest"]:
            return

        def size(recipe: str) -> int:
            try:
                return len(self.recipes.load(recipe)["nodes"])
            except SparkError:
                return 0

        was = [r for r in dict.fromkeys([name, self.data["previous"], *self.data["also"]]) if r]
        first = max(was, key=size)
        self.data.update(previous=first, also=[r for r in was if r != first])

    def _also(self, name: str) -> list[dict[str, Any]]:
        """The other models this workshop unloaded that can be loaded beside ``name``."""
        taken = set(self.recipes.load(name)["nodes"])
        taken |= {n for n, h in self._holding(self.recipes.deployments(check=False)).items() if h["recipe"] not in (name, self.data["rest"])}
        out = []
        for other in [self.data["previous"], *self.data["also"]]:
            try:
                r = self.recipes.load(other) if other and other != name else None
            except SparkError:
                r = None
            if r and not taken & set(r["nodes"]) and all(self.cluster.node(n).online for n in r["nodes"]):
                taken |= set(r["nodes"])
                out.append({"recipe": other, "title": r["title"], "nodes": list(r["nodes"])})
        return out

    def working(self, nodes: list[str]) -> dict[str, list[str]]:
        """Of these Sparks, the ones that are a workshop with something under way, and what it is."""
        modes, out = self.modes(), {}
        for n in nodes:
            busy = [d["name"] for d in self.at_work(n)] if modes.get(n) == "workshop" else []
            if busy:
                out[n] = busy
        return out

    def _prepare(self, ids: list[str]) -> None:
        """Run the provisioning script on every Spark at once, as jobs that survive this app; what is already there costs seconds."""
        started, key = self.clock(), self._prepare_key(ids)
        script = (ASSETS / "provision.sh").read_text(encoding="utf-8")
        jobs = {}
        ready = [n for n in self.seen if self._prepare_key([n]) == "prepare"]
        for n in [n for n in ids if ready and n not in ready]:
            node = self.cluster.node(n)
            self._step("prepare", text(f"{node.conf['name']}: trayendo las herramientas de otra", f"{node.conf['name']}: bringing the tools from another one"))
            self.borrow(node, TOOLS, ready)
            self._check_cancel()
        for n in ids:
            node = self.cluster.node(n)
            self._upload(node, "provision.sh", script)
            jobs[n] = self.jobs.start(n, f"bash {self._remote('provision.sh')}", kind="workshop", title=f"Preparar taller en {node.conf['name']}",
                                      env={"TALLER_ROOT": self._expand(node, self.root), "TALLER_VERSION": VERSION})["id"]
        left = dict(jobs)
        while left:
            rows = {n: self.jobs.get(j) for n, j in left.items()}
            where = []
            for n, job in rows.items():
                name = self.cluster.node(n).conf["name"]
                p = progress_of(job["log"])
                if job["state"] == "done":
                    left.pop(n)
                elif job["state"] != "running":
                    raise SparkError("remote_failed", f"{name}: preparing it failed.", hint=job["log"][-500:])
                elif p:
                    where.append((name, p))
            if where:
                es = "; ".join(f"{name}: {p.get('es', '')}" for name, p in where)
                en = "; ".join(f"{name}: {p.get('en', '')}" for name, p in where)
                self._step("prepare", text(es, en))
            else:
                self._step("prepare")
            if left:
                try:
                    self._check_cancel()
                except Stopped:
                    if self._cancel.is_set():           # cancelled by a person: a preparation left on its own would go on
                        for j in left.values():
                            self.jobs.cancel(j)
                    raise
                self.sleep(1.5)
        self._protect(ids)
        self._remember_time(key, self.clock() - started)
        self._step("prepare", text("Listas", "Ready"), done=True)

    def _protect(self, ids: list[str]) -> None:
        """The limits of a workshop on each Spark: the GPU clock and the guard that shares out the cores and pauses before the heat."""
        s = self.cluster.settings
        self._cap_gpu(ids)
        config = {"cores": s["workshop_cores"], "cores_gpu": s["workshop_cores_gpu"], "cut_c": s["workshop_cut_c"], "board_cut_c": s["workshop_board_cut_c"]}
        code = (REMOTE_DIR / "guard.py").read_text(encoding="utf-8")
        config["code"] = self._guard_code()
        for n, res in (self._everywhere(ids, "guard_start", timeout=60, code=code, config=config) if ids else {}).items():
            self._note(f"{n}: " + (f"{s['workshop_cores']} núcleos, {s['workshop_cores_gpu']} con la GPU en marcha, pausa a {s['workshop_cut_c']:.0f} °C" if res.get("up") else f"sin freno de calor: {res.get('error')}"))

    @staticmethod
    def _guard_code() -> str:
        """Which guard this app brings, to tell it from the one that is running on a Spark."""
        return hashlib.sha256((REMOTE_DIR / "guard.py").read_bytes()).hexdigest()[:10]

    def _unprotect(self, ids: list[str]) -> None:
        """The cores go back to how they were. The ceiling of the GPU clock stays: it is what keeps the machine from switching itself off."""
        self._everywhere(ids, "guard_stop", timeout=60)

    def _keep_protected(self) -> None:
        """A Spark that restarted while it was a workshop lost its limits: they are put back. So is the guard of an earlier version of this app."""
        if self.clock() - getattr(self, "_protected", 0.0) < 60:
            return
        guards, mine = {n: (self.seen.get(n) or {}).get("guard") or {} for n in self.data["nodes"]}, self._guard_code()
        lost = [n for n, v in self.data["nodes"].items() if v.get("open") and n in self.cluster.nodes and self.cluster.node(n).online
                and self.clock() - ((self.seen.get(n) or {}).get("read") or 0) < 60 and not (guards[n].get("up") and guards[n].get("code") == mine)]
        if lost:
            self._protected = self.clock()
            for n in lost:
                self.data["capped"].pop(n, None)
            self._protect(lost)

    def _cap_gpu(self, ids: list[str]) -> None:
        mhz, capped = int(self.cluster.settings["workshop_gpu_mhz"] or 0), self.data["capped"]
        ids = [n for n in ids if mhz and capped.get(n) != mhz]
        for n, res in (self._everywhere(ids, "gpu_cap", mhz=mhz) if ids else {}).items():
            if res.get("ok"):
                capped[n] = mhz
            self._note(f"{n}: reloj de la GPU hasta {mhz} MHz" + (f" ({res['own']})" if res.get("own") else "") + ("" if res.get("ok") else f" no: {res.get('said') or res.get('error')}"))
        self._save()

    def gpu_risk(self, node: Any) -> Optional[dict[str, str]]:
        """Asked before each job that uses the GPU: ``None`` when its clock has its ceiling, seen on the machine now, or why it is not safe."""
        mhz = int(self.cluster.settings["workshop_gpu_mhz"] or 0)
        if not mhz:
            return None
        res = self._everywhere([node.id], "gpu_cap", mhz=mhz).get(node.id) or {}
        if res.get("ok"):
            self.data["capped"][node.id] = mhz
            return None
        self.data["capped"].pop(node.id, None)
        name, said = node.conf["name"], res.get("said") or res.get("error") or ""
        self._note(f"{node.id}: sin tope en el reloj de la GPU: {said}")
        return text(f"{name}: el reloj de la GPU no tiene tope y un pico de consumo la apagaría. En ella: sudo nvidia-smi -lgc 300,{mhz}",
                    f"{name}: the GPU clock has no ceiling and a peak of power would switch it off. On it: sudo nvidia-smi -lgc 300,{mhz}")

    def borrow(self, node: Any, paths: list[str], sources: list[str], tell: Optional[Callable[[str, int, int], None]] = None) -> list[str]:
        """Bring what another Spark already has in its ``tools`` instead of downloading it again: the house's network is faster than the street's.
        Only what is missing here, and only a courtesy: whoever needs it checks it and downloads what did not come."""
        here, brought = self._expand(node, self.root), []
        for source_id in sources:
            source = self.cluster.nodes.get(source_id)
            if source is None or source.id == node.id or not source.online or not hasattr(source.transport, "pipe_to") or self._expand(source, self.root) != here:
                continue
            want = [p for p in paths if p not in brought]
            listing = "cd {0}/tools 2>/dev/null && for p in {1}; do for f in $p; do [ -e \"$f\" ] && echo \"$f\"; done; done; true".format(q(here), " ".join(want))
            theirs = [ln for ln in source.transport.run(listing, timeout=30).out.splitlines() if ln]
            ours = set(node.transport.run(listing, timeout=30).out.splitlines())
            missing = [p for p in theirs if p not in ours]
            if not missing:
                continue
            names = " ".join(q(p) for p in missing)
            size = source.transport.run(f"cd {q(here)}/tools && du -scb {names} | tail -1 | cut -f1", timeout=120).out.strip()
            total, told = int(size) if size.isdigit() else 0, [0.0]

            def seen(done: int) -> None:
                if tell and time.monotonic() - told[0] > 1.5:
                    told[0] = time.monotonic()
                    tell(source.conf["name"], done, total)

            stage = f"{here}/tmp/.traido-{uuid.uuid4().hex[:8]}"
            try:
                source.transport.pipe_to(f"tar -C {q(here)}/tools -cf - {names}", node.transport, f"mkdir -p {q(stage)} && tar -C {q(stage)} -xf -", seen=seen)
                moves = "; ".join(f"mkdir -p {q(posixpath.dirname(f'{here}/tools/{p}'))}; [ -e {q(f'{here}/tools/{p}')} ] || mv {q(f'{stage}/{p}')} {q(f'{here}/tools/{p}')}" for p in missing)
                node.transport.run(moves, timeout=120)
                brought += missing
            except SparkError as exc:
                log.info("borrow from %s: %s", source_id, exc.message)
            node.transport.run(f"[ -d {q(stage)} ] && find {q(stage)} -delete", timeout=120)
        return brought

    def _remote(self, name: str) -> str:
        return f"{self.cluster.settings['remote_dir']}/workshop/{name}"

    @staticmethod
    def _expand(node: Any, path: str) -> str:
        home = (node.metrics or {}).get("home") or ""
        return home + path[1:] if path.startswith("~/") and home else path

    def _upload(self, node: Any, name: str, content: str) -> None:
        put(node, self._expand(node, self._remote(name)), content.replace("\r\n", "\n").encode("utf-8"))

    def close(self, nodes: Optional[list[str]] = None, *, recipe: str = "", grace_s: Optional[float] = None, by: str = "", why: str = "person", only: bool = False) -> dict[str, Any]:
        """Back to the model: warn, wait, stop what is left, free the memory, load the recipe and make sure it answers. The other models that
        were unloaded for the workshop come back after it, unless ``only`` that one is wanted."""
        self.look()
        plan = self.plan("close", nodes, recipe=recipe, grace_s=grace_s, only=only)
        if plan["blockers"]:
            raise SparkError("conflict", plan["blockers"][0]["en"], plan=plan)
        name, ids, grace = plan["recipe"], plan["nodes"], plan["grace_s"]
        holder = self._holding(self.deployments())
        r = self.recipes.load(name)
        main, also, put = list(r["nodes"]), [] if only else plan["also"], [u["recipe"] for u in plan["unloads"]]
        there = all((holder.get(n) or {}).get("recipe") == name and holder[n]["state"] == "running" for n in main) and (
            r["kind"] != "chat" or bool(self.ask(self.recipes.base_url(r) + r["api_path"], r["served_model_name"], QUESTION).get("ok")))
        if there and not also:
            raise SparkError("invalid", f"{r['title']} is loaded and answering.", already=True)
        if there:                                       # only the others are missing: nothing is touched where it answers
            ids = [n for x in also for n in x["nodes"]]
            plan["steps"] = [s for s in plan["steps"] if s["id"] not in ("free", "load", "answer")]
        other = sorted({h["recipe"] for n, h in holder.items() if n in ids and h["recipe"] not in (name, *put)})
        if other:
            raise SparkError("conflict", f"{', '.join(other)} is loaded on those Sparks.", hint="Unload it first.", conflicts=other)

        def work() -> None:
            self._empty(ids, plan["names"], grace)
            self._bell_off()
            for extra in put:                           # the one that kept the other Sparks busy meanwhile
                self._unload_leftovers(extra, self.recipes.load(extra)["nodes"])
            if not there:
                self._unload_leftovers(name, main)
                self._free(name, main, plan["names"])
            self._check_cancel()
            with self._lock:
                for n in ids:
                    self.data["nodes"].pop(n, None)
                self._save()
            if not there:
                self._load(name, "load")
                self._answers(name)
            for x in also:
                self._load_beside(x, plan["names"])
            self._settle(ids, [x["recipe"] for x in plan["also"]] if only else [])
            self._tell("model_ready", {"recipe": name, "nodes": ids, "seconds": round(self.clock() - self.operation["started"]), "answer": self.operation.get("answer")})

        return self._begin("close", ids, plan["steps"], work, by=by, why=why, recipe=name, title=plan["title"])

    def leave(self, nodes: Optional[list[str]] = None, *, grace_s: Optional[float] = None, by: str = "") -> dict[str, Any]:
        """Close the workshop of those Sparks and load nothing: what is left there is warned and stopped, and they stay free. The model that was
        unloaded can still come back, and its doorbell goes on answering."""
        self.look()
        plan = self.plan("leave", nodes, grace_s=grace_s)
        if plan["blockers"]:
            raise SparkError("conflict", plan["blockers"][0]["en"], plan=plan)
        ids = plan["nodes"]

        def work() -> None:
            self._empty(ids, plan["names"], plan["grace_s"])
            with self._lock:
                for n in ids:
                    self.data["nodes"].pop(n, None)
                self.data["holds"] = {k: h for k, h in self.data["holds"].items() if h["node"] not in ids}
                self._save()

        return self._begin("leave", ids, plan["steps"], work, by=by)

    def _empty(self, ids: list[str], names: dict[str, str], grace: float) -> None:
        """Warn whoever works on those Sparks, wait, stop what is left and give the cores back."""
        if grace:
            until = self.clock() + grace
            message = {"es": f"El taller se cierra a las {time.strftime('%H:%M', time.localtime(until))}: guarda, haz commit y entrega.",
                       "en": f"The workshop closes at {time.strftime('%H:%M', time.localtime(until))}: save, commit and hand in.", "at": until}
            self._step("warn", expected=grace)
            self._everywhere(ids, "notice", notice=message)
            self._tell("closing", {"at": until, "nodes": ids, "names": [names[n] for n in ids]})
            try:
                while self.clock() < until:
                    self._check_cancel()
                    left = [d for n in ids for d in self.at_work(n)]
                    if not left:
                        break
                    self._step("warn", text(f"{'Queda' if len(left) == 1 else 'Quedan'} {len(left)} en marcha", f"{len(left)} still running"))
                    self.sleep(3.0)
                    self.look(ids)
            except Stopped:
                self._everywhere(ids, "notice")
                raise
            self._step("warn", text("Avisados", "Warned"), done=True)
        self._check_cancel()
        self._step("stop")
        if self.tasks:
            self.tasks.stop_all(ids, reason="closing")
        stopped = self._everywhere(ids, "stop", timeout=60)
        stuck = [f"{names[n]}: {p['command']}" for n, r in stopped.items() for p in r.get("left") or []]
        if stuck:
            raise SparkError("remote_failed", "Something in the workshop does not stop.", hint="; ".join(stuck)[:400])
        count = sum(r.get("stopped") or 0 for r in stopped.values())
        self._step("stop", text(f"{count} procesos parados" if count else "No quedaba nada", f"{count} processes stopped" if count else "Nothing was left"), done=True)
        self._everywhere(ids, "notice")
        self._unprotect(ids)

    def _load_beside(self, other: dict[str, Any], names: dict[str, str]) -> None:
        """Another model that was loaded before the workshop. The main one already answers: if this one fails it is told, and nothing is undone."""
        self._step("also", text(f"Cargando {other['title']}", f"Loading {other['title']}"))
        try:
            self._unload_leftovers(other["recipe"], other["nodes"])
            self._free(other["recipe"], other["nodes"], names, step="also")
            self._load(other["recipe"], "also")
        except SparkError as exc:
            self._step("also", text(f"{other['title']} no ha cargado: {exc.message}"[:200], f"{other['title']} did not load: {exc.message}"[:200]), done=True)
            self._push(f"{other['title']} no ha vuelto", exc.message, priority="high", key=f"workshop:also:{other['recipe']}:{self.operation['id']}")

    def _settle(self, ids: list[str], left: Optional[list[str]] = None) -> None:
        """The model is back on those Sparks: nothing of the workshop is left pending there. ``left``: what still has to come back somewhere else."""
        left = left or []
        with self._lock:
            for n in ids:
                self.data["nodes"].pop(n, None)
            self.data["holds"] = {k: h for k, h in self.data["holds"].items() if h["node"] not in ids}
            back = self.data["returns"] if left else None
            self.data.update(returns={**back, "recipe": ""} if back else None, demand=None, previous=left[0] if left else "", also=left[1:], rest="")
            self._save()

    def _unload_leftovers(self, name: str, ids: list[str]) -> None:
        """The recipe is loaded but does not answer, or was left halfway: a clean load needs it gone."""
        state = (self.recipes.state.get(name) or {}).get("state", "stopped")
        if state in ("stopped", "unknown") and not self.recipes.probe_health(self.recipes.load(name)).get("up"):
            return
        self._step("stop", text("Descargando lo que quedó a medias", "Unloading what was left halfway"))
        self.recipes.stop(name, wait=True)
        if (self.recipes.state.get(name) or {}).get("state") != "stopped":
            raise SparkError("remote_failed", (self.recipes.state.get(name) or {}).get("message") or f"{name} did not stop.")
        for n in ids:
            self.cluster.probe(self.cluster.node(n))

    def _everywhere(self, ids: list[str], op: str, timeout: float = 40.0, **args: Any) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}

        def one(n: str) -> None:
            try:
                out[n] = self.helper(n, op, timeout, **args)
            except SparkError as exc:
                out[n] = {"error": exc.message}

        threads = [threading.Thread(target=one, args=(n,), daemon=True) for n in ids]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=timeout + 10)
        return out

    def _free(self, recipe: str, ids: list[str], names: dict[str, str], step: str = "free") -> None:
        self._step(step)
        need = float(self.recipes.load(recipe)["memory_gb"] or 0) * 1e9
        rows = self._everywhere(ids, "free", timeout=90)
        for n in ids:
            self.cluster.probe(self.cluster.node(n))
        short = {n: r for n, r in rows.items() if r.get("available") is not None and r["available"] < need}
        if short:
            who = "; ".join(f"{names[n]}: {r['available'] / 1e9:.0f} GB libres de {need / 1e9:.0f}, lo que más ocupa es "
                            + ", ".join(f"{t['command'][:40]} ({t['rss'] / 1e9:.0f} GB)" for t in (r.get("top") or [])[:2]) for n, r in short.items())
            raise SparkError("remote_failed", "There is not enough free memory for the model.", hint=who)
        self._step(step, text("Memoria libre", "Memory free"), done=step == "free")

    def _load(self, recipe: str, step: str) -> None:
        started = self.clock()
        self._step(step, expected=self._load_s(recipe)[0])
        self.recipes.start(recipe)
        while True:
            st = self.recipes.state.get(recipe, {})
            state = st.get("state")
            if state == "running":
                break
            if state in ("failed", "stopped"):
                raise SparkError("remote_failed", st.get("message") or f"{recipe} did not load.")
            if self._cancel.is_set():
                self._step(step, text("Dejando de cargar", "Stopping the load"))
                self.recipes.stop(recipe, wait=True)
                raise Stopped()
            if st.get("message"):
                self._step(step, text(st["message"], st["message"]))
            if self._closing.is_set():
                raise Stopped()
            self.sleep(2.0)
        self._remember_time(f"load:{recipe}", self.clock() - started)
        self._step(step, text("Cargado", "Loaded"), done=True)

    def _answers(self, recipe: str) -> None:
        """The proof: the model is asked something and has to say something back."""
        r = self.recipes.load(recipe)
        self._step("answer")
        if r["kind"] != "chat":
            self._step("answer", text("El servidor contesta", "The server answers"), done=True)
            return
        last = ""
        for attempt in range(4):
            self._check_cancel()
            res = self.ask(self.recipes.base_url(r) + r["api_path"], r["served_model_name"], QUESTION)
            if res.get("ok"):
                with self._lock:
                    self.operation["answer"] = {"text": res["text"][:200], "seconds": res["seconds"]}
                self._step("answer", text(f"Contesta en {res['seconds']:.1f} s", f"Answers in {res['seconds']:.1f} s"), done=True)
                return
            last = str(res.get("error") or "")
            self._step("answer", text(f"Aún no contesta: {last}"[:200], f"Not answering yet: {last}"[:200]))
            self.sleep(5.0 * (attempt + 1))
        raise SparkError("remote_failed", "The server is up but the model does not answer.", hint=last[:300])

    # ------------------------------------------------------------------ the doorbell
    def _bell_text(self) -> dict[str, Any]:
        r = self._returns_view() or {}
        back = r.get("ready_at") or r.get("at")
        when = time.strftime("%H:%M", time.localtime(back)) if back else ""
        es = "El modelo está descargado: las Sparks están en modo taller." + (f" Vuelve hacia las {when}." if when else " Se vuelve a cargar desde Prometheus o desde el Hub.")
        en = "The model is unloaded: the Sparks are in workshop mode." + (f" Back around {when}." if when else " Load it again from Prometheus or from the Hub.")
        return {"text": f"{es} / {en}", "back": back}

    def _bell_place(self, unloads: list[dict[str, Any]], rest: str = "") -> Optional[tuple[str, int]]:
        """Where whoever wants the model asks for it: the head and port of the one unloaded, or of the one that will come back."""
        name = unloads[0]["recipe"] if unloads else self.return_recipe()
        if not name:
            return None
        try:
            r = self.recipes.load(name)
            taken = self.recipes.load(rest) if rest else None
        except SparkError:
            return None
        if taken and taken["port"] == r["port"] and r["head"] in taken["nodes"]:
            return None
        return (r["head"], r["port"]) if self.cluster.node(r["head"]).online else None

    def _ring(self, node_id: str, port: int) -> None:
        with self._lock:
            self.data["bell"] = {"node": node_id, "port": port}
        try:
            res = self.helper(node_id, "bell_start", port=port, code=(REMOTE_DIR / "doorbell.py").read_text(encoding="utf-8"), message=self._bell_text())
            self._note(f"timbre en {node_id}:{port}: {'puesto' if res.get('up') else res.get('error') or 'no'}")
        except SparkError as exc:                       # a courtesy: the workshop is open all the same
            self._note(f"sin timbre en {node_id}:{port}: {exc.message}")

    def _make_room(self, recipe: dict[str, Any]) -> None:
        """A model that is loaded from anywhere finds its port free: the doorbell leaves it."""
        bell = self.data.get("bell")
        if bell and bell["port"] == recipe["port"] and bell["node"] in recipe["nodes"]:
            self._bell_off()

    def _bell_off(self) -> None:
        for node in self.cluster.enabled():
            if node.online and ((self.seen.get(node.id) or {}).get("bell") or {}).get("up") or (self.data.get("bell") or {}).get("node") == node.id:
                try:
                    self.helper(node.id, "bell_stop")
                except SparkError as exc:
                    self._note(f"timbre: {exc.message}")
        self.data["bell"] = None

    # ------------------------------------------------------------------ coming back by itself
    def set_returns(self, returns: Optional[dict[str, Any]], by: str = "") -> Optional[dict[str, Any]]:
        with self._lock:
            self.data["returns"] = {**clean_returns(returns, self.clock()), "set": self.clock(), "by": by} if returns else None
            self._save()
        bell = self.data.get("bell")
        if bell:
            try:
                self.helper(bell["node"], "bell_message", message=self._bell_text())
            except SparkError:
                log.debug("bell message", exc_info=True)
        self._tell("changed", {"returns": self.data["returns"]})
        return self._returns_view()

    def need(self, who: str, why: str = "", *, person: bool = True) -> dict[str, Any]:
        """Somebody needs the model while it is unloaded. It comes back now if that was agreed (``returns.demand``); otherwise it is noted."""
        with self._lock:
            d = self.data["demand"] or {"count": 0, "first": self.clock(), "who": {}}
            d["count"] += 1
            d.update(last=self.clock(), why=why[:300], by=who[:80])
            row = d["who"].setdefault(who[:80], {"n": 0})
            row.update(n=row["n"] + 1, last=self.clock(), person=person)
            self.data["demand"] = d
            self._save()
        r = self.data["returns"] or {}
        changing = bool(self.operation and self.operation["state"] == "running")
        comes = bool(r.get("demand") and person and not changing and self._any_open())
        if comes:
            self._return("demand")
        return {"ok": True, "returning": comes or bool(changing and self.operation["kind"] == "close"), "demand": self.data["demand"], "returns": self._returns_view(),
                "message": self._bell_text()["text"]}

    def _any_open(self) -> bool:
        return any(v.get("open") for v in self.data["nodes"].values())

    def quiet_since(self) -> Optional[float]:
        return self.data.get("quiet_since")

    def modes(self) -> dict[str, str]:
        """Spark -> its mode now, from what is already known: cheap, for whoever watches over the model."""
        holder = self._holding(self.recipes.deployments(check=False))
        return {n.id: self.mode(n, holder.get(n.id)) for n in self.cluster.nodes.values()}

    def outlook(self) -> dict[str, Any]:
        """What another part of this app needs before touching the model: ``modes``, ``changing``, the ``recipe`` that has to come back and ``returns``."""
        op, modes, self._asked = self.operation, self.modes(), time.monotonic()
        return {"modes": modes, "changing": bool(op and op["state"] == "running"), "recipe": self.return_recipe(), "returns": self._returns_view(),
                "working": {n: [d["name"] for d in self.at_work(n)] for n, mode in modes.items() if mode == "free"}}

    def lend(self, want: str = "") -> bool:
        """Work arrives and no Spark is a workshop. One without a model becomes it by itself: nothing has to be unloaded, so there is nobody to ask."""
        op = self.operation
        if op and op["state"] == "running" or self.clock() < getattr(self, "_lend_again", 0.0):
            return False
        modes = self.modes()
        free = [n for n in self.cluster.enabled() if n.online and modes.get(n.id) == "free" and not self.reserved(n) and (not want or n.id == want)]
        if not free:
            return False
        self._lend_again = self.clock() + 300

        def room(n: Any) -> tuple[float, float]:
            m = n.metrics or {}
            return -((m.get("gpu") or {}).get("util") or 0), (m.get("memory") or {}).get("available") or 0

        try:
            self.open([max(free, key=room).id], by="task")
        except SparkError as exc:
            log.info("workshop lend: %s", exc.message)
            return False
        return True

    def bring_back(self, why: str = "house") -> dict[str, Any]:
        """The return to the model now, as if its time had come: the same warnings, checks and later tries."""
        op = self.operation
        if not op or op["state"] != "running":
            with self._lock:
                self.data["returns"] = {**(self.data["returns"] or {"at": self.clock(), "recipe": "", "grace_s": None}), "tries": 0, "next_try": None}
            self._return(why)
        return self._operation_view() or {}

    def _return(self, why: str) -> None:
        name = (self.data["returns"] or {}).get("recipe") or self.return_recipe()
        away = [n for n in (self.recipes.load(name)["nodes"] if name else []) if not self.cluster.node(n).online]
        if away and self.data["returns"] is not None:      # after a power cut each Spark takes its time: waiting for them is not a failed try
            with self._lock:
                names = ", ".join(self.cluster.node(n).conf["name"] for n in away)
                self.data["returns"].update(next_try=self.clock() + 60, why=why, error=f"{names} no contesta")
                self._save()
            return
        try:
            self.close(recipe=(self.data["returns"] or {}).get("recipe") or "", grace_s=(self.data["returns"] or {}).get("grace_s"), by="prometheus", why=why)
        except SparkError as exc:
            if exc.details.get("already"):               # somebody loaded it meanwhile, or it needed more time to answer
                self._settle([n for n, v in self.data["nodes"].items() if self._holding(self.deployments()).get(n)])
                return
            log.warning("workshop return (%s): %s", why, exc.message)
            self._failed_return(exc.message)

    def _failed_return(self, message: str) -> None:
        with self._lock:
            r = self.data["returns"]
            if r is None:
                return
            r["tries"] = int(r.get("tries") or 0) + 1
            r["next_try"] = self.clock() + RETRY_S if r["tries"] < RETRIES else None
            r["error"] = message
            self._save()
        again = r["next_try"]
        self._push("El modelo no ha vuelto", f"{message} " + (f"Se intenta otra vez a las {time.strftime('%H:%M', time.localtime(again))}." if again else "Ya no se intenta más: cárgalo desde Prometheus."),
                   priority="high", key=f"workshop:return:{r['tries']}")

    def tick(self) -> None:
        now = self.clock()
        watched = time.monotonic() - self._touched < 60
        opened = self._any_open()
        running = bool(self.operation and self.operation["state"] == "running")
        every = WATCHED_S if watched or running else IDLE_LOOK_S
        loose = time.monotonic() - getattr(self, "_asked", -1e9) < 60 and "free" in self.modes().values()      # the first page says who works where there is no model
        if (watched or opened or running or loose) and now - getattr(self, "_looked", 0.0) >= every:
            self._looked = now
            self.look()
        if self.tasks:
            self.tasks.tick()
        self._learn_loads()
        if self._resume and not running:
            again, self._resume = self._resume, None
            if self.data["returns"] is None:
                self.data["returns"] = {"at": now, "recipe": again["recipe"], "grace_s": 0.0}
            self._return("resume")
            return
        if running:
            return
        self._keep_protected()
        last = self.operation
        r = self.data["returns"]
        if last and last["kind"] == "close" and last["state"] == "failed" and last.get("why") not in ("person", None) and not last.get("told"):
            last["told"] = True
            self._failed_return((last.get("error") or {}).get("es") or "")
            r = self.data["returns"]
        if last and last["kind"] == "close" and last["state"] == "done" and last.get("why") not in ("person", None) and not last.get("told"):
            last["told"] = True
            self._save()
            self._push("El modelo ha vuelto", f"{last.get('title')}: cargado y contestando en {round((last['ended'] - last['started']) / 60)} min.", key=f"workshop:ready:{last['id']}")
        if not r:
            return
        if r.get("next_try"):
            if now >= r["next_try"]:
                r["next_try"] = None
                self._return(r.get("why") or (last or {}).get("why") or "at")
            return
        if r.get("tries"):
            return
        self._count_rings()
        if r.get("at") and now >= r["at"]:
            self._return("at")
        elif opened and r.get("idle") and self._quiet_long_enough(now, float(r.get("idle_min") or 10) * 60):
            self._return("idle")

    def _quiet_long_enough(self, now: float, need: float) -> bool:
        busy = bool(self.tasks and self.tasks.pending()) or bool(self.holds())
        for n, v in self.data["nodes"].items():
            seen = self.seen.get(n) or {}
            if not v.get("open"):
                continue
            if now - (seen.get("read") or 0) > 120:
                return False                            # not measured lately: never conclude that nobody is there
            busy = busy or any((u["cpu"] or 0) >= QUIET_CPU or (u["gpu_mb"] or 0) > 0 for u in seen.get("uses") or [])
        opened = max((v.get("since") or now for v in self.data["nodes"].values() if v.get("open")), default=now)
        if busy:
            self.data["quiet_since"] = None
            return False
        since = self.data.get("quiet_since") or now
        self.data["quiet_since"] = max(since, opened)
        return now - self.data["quiet_since"] >= need

    def _count_rings(self) -> None:
        """The doorbell's own count becomes demand, so asking the server is enough to be heard."""
        bell = self.data.get("bell")
        if not bell:
            return
        state = (self.seen.get(bell["node"]) or {}).get("bell") or {}
        asked, before = int(state.get("asked") or 0), int(bell.get("asked") or 0)
        if asked <= before:
            return
        bell["asked"] = asked
        last = state.get("last") or {}
        name = self.clients.identity(last["from"]).get("name") if last.get("from") else ""
        self.need(name or last.get("from") or "?", last.get("agent") or "", person=last.get("origin") != "background")

    def _learn_loads(self) -> None:
        """A model loaded from any page teaches how long it takes."""
        if self.operation and self.operation["state"] == "running":
            return
        known = self.data["learned"]
        for name, st in list(self.recipes.state.items()):
            a, b = st.get("started"), st.get("ready_at")
            if st.get("state") == "running" and a and b and not st.get("external") and known.get(name) != b and 5 < b - a < 7200:
                known[name] = b
                times = self.data["times"].get(f"load:{name}") or []
                if not times or abs(times[-1] - (b - a)) > 20:
                    self._remember_time(f"load:{name}", b - a)
                self._save()


def clean_returns(raw: dict[str, Any], now: float) -> dict[str, Any]:
    """``{at?: seconds since 1970 or "HH:MM", idle?: bool, idle_min?, demand?: bool, recipe?, grace_s?}``, checked."""
    at = raw.get("at")
    if isinstance(at, str) and at.strip():
        try:
            h, m = (int(x) for x in at.strip().split(":"))
            t = time.localtime(now)
            at = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, 0, 0, 0, -1))
        except (ValueError, OverflowError):
            raise SparkError("invalid", f"{raw.get('at')!r} is not a time.", hint="Use HH:MM or seconds since 1970.") from None
        if at <= now:
            at = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, h, m, 0, 0, 0, -1))
    if at is not None and at != "" and not isinstance(at, (int, float)):
        raise SparkError("invalid", "at must be HH:MM or seconds since 1970.")
    out = {"at": float(at) if at else None, "idle": bool(raw.get("idle")), "idle_min": min(max(float(raw.get("idle_min") or 10), 1.0), 240.0),
           "demand": bool(raw.get("demand")), "recipe": str(raw.get("recipe") or ""), "grace_s": raw.get("grace_s")}
    if not (out["at"] or out["idle"] or out["demand"]):
        raise SparkError("invalid", "Say when it comes back: at (HH:MM), idle or demand.")
    return out


def progress_of(log_text: str) -> Optional[dict[str, Any]]:
    """The last ``@@{...}`` line of a log: how a script says how it goes."""
    import json

    for line in reversed((log_text or "").splitlines()):
        if line.startswith("@@"):
            try:
                data = json.loads(line[2:])
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return None


def put(node: Any, path: str, data: bytes, mode: int = 0o755) -> None:
    """Write a file on a Spark, with its folders."""
    import posixpath

    with node.transport.sftp_lock:
        sftp = node.transport.sftp()
        folder, acc = posixpath.dirname(path), ""
        for part in folder.strip("/").split("/"):
            acc += "/" + part
            try:
                sftp.stat(acc)
            except FileNotFoundError:
                sftp.mkdir(acc)
        with sftp.open(path, "wb") as fh:
            fh.write(data)
        sftp.chmod(path, mode)


def ask_model(base_url: str, model: str, question: str) -> dict[str, Any]:
    """One short question to a chat server: ``{ok, text, seconds}``. Thinking out loud counts as answering; the same token over and over does not."""
    import httpx

    started = time.monotonic()
    try:
        r = httpx.post(base_url.rstrip("/") + "/chat/completions", timeout=httpx.Timeout(120.0, connect=5.0),
                       json={"model": model, "messages": [{"role": "user", "content": question}], "max_tokens": 160, "temperature": 0})
        if r.status_code != 200:
            return {"ok": False, "error": f"HTTP {r.status_code}: {r.text[:200]}"}
        message = r.json()["choices"][0]["message"]
    except Exception as exc:  # noqa: BLE001 - every failure is an answer here
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
    said = str(message.get("content") or "").strip()
    thought = str(message.get("reasoning_content") or message.get("reasoning") or "").strip()
    words = (said or thought).split()
    if not any(ch.isalpha() for ch in said + thought):
        return {"ok": False, "error": "it answered nothing"}
    if len(words) > 20 and len(set(words)) <= 3:
        return {"ok": False, "error": "it repeats itself"}
    return {"ok": True, "text": said or thought, "seconds": round(time.monotonic() - started, 2)}
