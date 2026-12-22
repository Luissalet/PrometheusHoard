"""Everything the app does, wired once: settings, the cluster and its poller, files, models, jobs, recipes, power and live serving figures."""

from __future__ import annotations

import logging
import threading
import time
from contextlib import ExitStack
from typing import Any, Optional

from .alerts import Alerts
from .clients import Clients
from .cluster import Cluster, ssh_factory
from .config import Config, Settings, norm_ip
from .desktop import Desktop
from .errors import SparkError
from .files import Files
from .hoard_link import family
from .hoard_link.atomic import read_json, write_json_atomic
from .hoard_link.tokens import read_or_create_token
from .history import MetricsStore
from .jobs import Jobs
from .modelq import ModelQueue
from .models import Models
from .plans import Plans
from .power import Power
from .recipes import Recipes
from .recovery import Recovery
from .router import Router
from .thermal import Thermal
from .serving import Serving
from .speedcard import SpeedCards
from .transport import run_script
from . import APP_ID
from .house import House
from .relay.desk import Relay
from .workshop import Tasks, Workshop
from .xidwatch import XidWatch

log = logging.getLogger("prometheus")


class Services:
    def __init__(self, config: Config, *, world: Any = None, hf_size: Any = None):
        self.config = config
        config.paths.ensure()
        self.token = read_or_create_token(config.token_path)
        self.settings = Settings(config.settings_path)
        self.world = world
        factory = ssh_factory
        http = None
        if config.fake or world is not None:
            from .fake import FakeWorld, demo_recipes, fake_factory

            self.world = world or FakeWorld(config.data_dir / "demo-cluster")
            factory = fake_factory(self.world)
            demo_dir = config.data_dir / "demo-recipes"
            demo_recipes(demo_dir)
            if self.settings["recipes_dir"] != str(demo_dir):
                self.settings.update({"recipes_dir": str(demo_dir)})
            http = self.world.http
            hf_size = hf_size or (lambda repo, rev: 6144)
        self.events: list[dict[str, Any]] = []
        self._events_lock = threading.Lock()
        self.metrics = MetricsStore(config.history_path, days=lambda: self.settings["history_days"])
        self.cluster = Cluster(self.settings, factory, on_change=lambda kind, data: self.emit(f"node.{kind}", data), on_sample=self.metrics.add)
        self.jobs = Jobs(self.cluster, config.data_dir / "jobs.json", on_event=self._job_event)
        self.files = Files(self.cluster)
        self.models = Models(self.cluster, self.jobs, hf_size=hf_size, secrets=self.secrets)
        kwargs = {"http": http} if http else {}
        self.recipes = Recipes(self.cluster, self.jobs, config.state_path, on_event=self.emit, **kwargs)
        if self.world is not None:
            self.world.recipe_source = self.recipes.list
            self.recipes.sleep = lambda s: time.sleep(min(s, 0.2))
        self.power = Power(self.cluster, self.recipes, config.data_dir / "macs.json", on_event=self.emit,
                           **({"wol": lambda mac, b: self.world.wol.append(mac)} if self.world is not None else {}))
        self.serving = Serving(self.recipes.endpoints, config.serving_path, **({"getter": self.world.http_text} if self.world is not None else {}))
        recovery_kwargs = {}
        if self.world is not None:
            from contextlib import nullcontext
            recovery_kwargs = {"generate": lambda *args: {"error": "demo: no live canary requests"},
                               "coordinate": lambda recipe: nullcontext(lambda: None)}
        self.recovery = Recovery(self.recipes, self.jobs, self.serving, config.data_dir / "recovery.json", **recovery_kwargs)
        extra = {}
        if self.world is not None:
            extra = {"psutil_mod": self.world.psutil, "resolve": self.world.resolve, "route": lambda host: self.world.pc_address}
        self.clients = Clients(self.serving.infos, config.clients_path, runner=self._read_access_log, containers=self.recipes.log_containers,
                               names=lambda: self.settings["client_names"], spark_addrs=self.spark_addresses, node_name=self._node_name,
                               touched=lambda: self.serving.last_touch, **extra)
        self.speedcards = SpeedCards(self.recipes.endpoints, self.jobs, config.speedcards_path, get_json=self.recipes.http, get_text=self.serving.get,
                                     recipe=self.recipes.load, **({"transport": self.world.speed_transport()} if self.world is not None else {}))
        self.router = Router(self.recipes.endpoint_catalog, self.serving.live, self._node_metrics, self.settings, port=config.port,
                             **({"getter": self.world.http_text} if self.world is not None else {}))
        self.desktop = Desktop(self.cluster, self.jobs, config.desktop_path, on_event=self.emit)
        self.xid = XidWatch(self.cluster.enabled, config.xid_path, self._xid_options, notifier=None if self.world is not None else self._notify)
        self.alerts = Alerts(self.cluster, self.recipes, config.alerts_path, self._alert_options, emit=self.emit,
                             notifier=None if self.world is not None else self._notify)
        self.thermal = Thermal(self.cluster, self._thermal_rule, alerts=self.alerts)
        self.workshop = Workshop(self.cluster, self.recipes, self.jobs, self.serving, self.clients, config.workshop_path, emit=self.emit,
                                 notify=None if self.world is not None else self._notify,
                                 **({"ask": self.world.ask, "sleep": self.recipes.sleep} if self.world is not None else {}))
        self.tasks = Tasks(self.workshop, self.jobs, self.files, config.tasks_path, config.data_dir / "workshop" / "in")
        self.house = House(self, config.house_path, **({"asker": self.world.quiz, "sleep": self.recipes.sleep, "sender": self.world.phone, "hub": None, "here": "spark-spark3"} if self.world is not None else {}))
        self.relay = Relay(self, config.data_dir / "relay.json", demo=self.world)
        self.plans = Plans(self.cluster, self.recipes, config.data_dir / "plans.json", workshop=self.workshop, emit=self.emit,
                           notifier=None if self.world is not None else self._notify)
        self.modelq = ModelQueue(config.modelq_path, self.model_state, self.settings, names=lambda: self.settings["client_names"],
                                 emit=lambda kind, data: self.emit(f"model.{kind}", data), need=self._model_needed)
        self._bg: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # ------------------------------------------------------------------ lifecycle
    def _job_event(self, kind: str, data: dict[str, Any]) -> None:
        if data.get("kind") != "workshop_task":         # the workshop tells its own tasks, with their progress
            self.emit(kind, data)

    def start(self) -> None:
        if not self.config.background:
            return
        self.cluster.start()
        self.serving.start()
        self.clients.start()
        self.xid.start()
        self.workshop.start()
        self.house.start()
        if self.world is None:
            self.modelq.start()
        self._stop.clear()
        self._bg = threading.Thread(target=self._housekeeping, name="prometheus-housekeeping", daemon=True)
        self._bg.start()

    def _housekeeping(self) -> None:
        while not self._stop.wait(5.0):
            try:
                if self.jobs.active():
                    self.jobs.refresh()
                self.power.remember()
            except Exception:  # noqa: BLE001
                log.exception("housekeeping")
            try:
                self.alerts.check()
            except Exception:  # noqa: BLE001
                log.exception("alerts")
            try:
                self.thermal.check()
            except Exception:  # noqa: BLE001
                log.exception("thermal")
            try:
                self.plans.tick()
            except Exception:  # noqa: BLE001
                log.exception("plans")

    def stop(self) -> None:
        self._stop.set()
        steps = (self.modelq.stop, self.house.close, self.workshop.close_app, self.recovery.close, self.xid.stop, self.clients.stop, self.serving.stop,
                 self.cluster.stop, self.recipes.close, self.metrics.close)
        with ExitStack() as cleanup:
            for close in reversed(steps):
                cleanup.callback(close)

    # ------------------------------------------------------------------ events and secrets
    def emit(self, kind: str, data: dict[str, Any], *, wait: bool = False) -> bool:
        """To the app's own feed and to the bus of the family. With ``wait``, whether the Hub took it."""
        item = {"t": time.time(), "type": kind, **data}
        with self._events_lock:
            self.events.append(item)
            del self.events[:-200]
        if self.world is None:
            try:
                return family.emit(f"prometheus.{kind}", data, block=wait)
            except Exception:  # noqa: BLE001 - the hub may be closed
                return False
        return True

    def recent_events(self, after: float = 0.0) -> list[dict[str, Any]]:
        with self._events_lock:
            return [e for e in self.events if e["t"] > after]

    @property
    def secrets_path(self):
        return self.config.data_dir / "secrets.json"

    def secrets(self) -> dict[str, str]:
        return read_json(self.secrets_path, default={}) or {}

    def set_secret(self, key: str, value: str) -> None:
        data = self.secrets()
        if value:
            data[key] = value
        else:
            data.pop(key, None)
        write_json_atomic(self.secrets_path, data)

    # ------------------------------------------------------------------ alerts and long history
    def _alert_options(self) -> dict[str, Any]:
        return {"enabled": self.settings["alert_watch"], "after_s": self.settings["alert_after_s"], "notify": self.settings["alert_notify"]}

    def _thermal_rule(self) -> dict[str, Any]:
        return {"resume_c": self.settings["thermal_resume_c"], "slow_c": self.settings["thermal_slow_c"], "pause_c": self.settings["thermal_pause_c"]}

    def thermal_status(self, node: str = "", recipe: str = "") -> dict[str, Any]:
        """Whether the Sparks (all, one, or the ones a recipe runs on) are cool enough to keep the pace, with the rule and every reading."""
        nodes = [node] if node else list(self.recipes.load(recipe)["nodes"]) if recipe else None
        return self.thermal.status(nodes)

    def metrics_history(self, node: str = "", hours: float = 24.0) -> dict[str, Any]:
        """Per-minute history of the Sparks (all, or one) for the last ``hours``, bucketed for charts, with the incidents of that span."""
        ids = [self.cluster.node(node).id] if node else [n.id for n in self.cluster.nodes.values()]
        out = self.metrics.query(ids, hours)
        out["names"] = {n.id: n.conf["name"] for n in self.cluster.nodes.values() if n.id in ids}
        out["energy_price_kwh"] = self.settings["energy_price_kwh"]
        out["incidents"] = self.alerts.snapshot(hours=hours, node=node, limit=200)["incidents"]
        out["store"] = self.metrics.size()
        return out

    # ------------------------------------------------------------------ Xid watcher
    def _xid_options(self) -> dict[str, Any]:
        return {"enabled": self.settings["xid_watch"], "interval_s": self.settings["xid_interval_s"], "notify": self.settings["xid_notify"]}

    @staticmethod
    def _notify(title: str, body: str, **kwargs: Any) -> dict[str, Any]:
        """Through the family hub's notification facet (the vendored ``hoard_link``); it answers ``hub unreachable`` when no hub runs."""
        from .hoard_link import fam_notify

        return fam_notify.notify(title, body, **kwargs)

    # ------------------------------------------------------------------ clients of the model servers
    def _read_access_log(self, node_id: str, args: dict[str, Any]) -> dict[str, Any]:
        """The new access lines of a server's container, read on its head Spark (the collector's thread; one short remote helper)."""
        node = self.cluster.node(node_id)
        out = run_script(node.transport, "accesslog", args, timeout=30.0)
        if node.conf.get("proxy_jump") and isinstance(out, dict):
            out["ssh_client"] = ""        # the Spark sees the jump host, not this PC
        return out

    def _node_metrics(self, node_id: str) -> Optional[dict[str, Any]]:
        node = self.cluster.nodes.get(node_id)
        return node.metrics if node is not None and node.online else None

    def endpoint_catalog(self) -> dict[str, Any]:
        """What Faustus and the family read: the servers running now, with the request router first for models it spreads and the model
        queue in front of the default chat model."""
        return self.modelq.catalog(self.router.catalog())

    # ------------------------------------------------------------------ the model behind the queue
    def model_state(self) -> dict[str, Any]:
        """The server the queue talks to now, or why there is none and when it is expected: ``{targets, why, back_at, usual}``. ``usual`` is
        the one that would be there: its address and name are known with nothing loaded."""
        state = self._model_now()
        return state if state["targets"] else {**state, "usual": self._usual_model()}

    def _usual_model(self) -> Optional[dict[str, Any]]:
        try:
            name = self.workshop.return_recipe()
            row = next((d for d in self.recipes.deployments(check=False) if d["recipe"] == name and (d.get("kind") or "chat") == "chat"), None)
        except Exception:  # noqa: BLE001 - a recipe that cannot be read is no reason to say nothing
            return None
        return {"key": name, "base_url": row["base_url"].rstrip("/"), "models": [row["served_model_name"]], "engine": row["engine"]} if row and row["base_url"] else None

    def _model_now(self) -> dict[str, Any]:
        cat = self.router.catalog()
        first = (cat.get("chat") or {}).get("first")
        chats = [e for e in cat["endpoints"] if (e.get("kind") or "chat") == "chat"]
        chosen = next((e for e in chats if e["recipe"] == first), chats[0] if chats else None)
        if chosen is not None:
            engines = {e.get("engine") for e in chats if e["recipe"] in (chosen.get("replicas") or [])}
            return {"targets": [{"key": chosen["recipe"], "base_url": str(chosen["base_url"]).rstrip("/"), "models": list(chosen.get("models") or []),
                                 "engine": engines.pop() if chosen.get("router") and len(engines) == 1 else chosen.get("engine") or ""}], "why": "", "back_at": None}
        now = time.time()
        op = self.workshop._operation_view()
        if op and op["state"] == "running" and op["kind"] == "close":
            return {"targets": [], "why": "loading", "back_at": now + op["left_s"] if op.get("left_s") is not None else None}
        returns = self.workshop._returns_view() or {}
        back = returns.get("ready_at") or returns.get("at")
        if op and op["state"] == "running":
            return {"targets": [], "why": "unloaded", "back_at": back}
        states = {d["state"]: d for d in self.recipes.deployments(check=False) if d.get("kind", "chat") == "chat"}
        if "starting" in states:
            took, _ = self.workshop._load_s(states["starting"]["recipe"])
            return {"targets": [], "why": "loading", "back_at": (states["starting"].get("started") or now) + took if took else None}
        return {"targets": [], "why": "down" if "running" in states or "unknown" in states else "unloaded", "back_at": back}

    def _model_needed(self, app: str, task: str, person: bool) -> None:
        """Somebody asked for the model while the Sparks are a workshop: it comes back if that was agreed."""
        if self.model_state()["why"] == "unloaded":
            self.workshop.need(app, task, person=person)

    def _node_name(self, node_id: str) -> str:
        node = self.cluster.nodes.get(node_id)
        return node.conf["name"] if node else node_id

    def spark_addresses(self) -> dict[str, str]:
        """address -> Spark id for every address the Sparks are known by (LAN, CX7 fabric, the host the settings give)."""
        out: dict[str, str] = {}
        for node in self.cluster.nodes.values():
            for iface in ((node.metrics or {}).get("net") or {}).values():
                for cidr in iface.get("v4") or []:
                    ip = norm_ip(str(cidr).split("/", 1)[0])
                    if ip:
                        out[ip] = node.id
            for host in (node.conf.get("api_host"), node.conf.get("host")):
                ip = norm_ip(host)
                if ip:
                    out[ip] = node.id
        return out

    def serving_snapshot(self, recipe: Optional[str] = None, *, series: bool = True, clients: bool = True) -> dict[str, Any]:
        """Live figures of the servers (``Serving``) and, per server, who is using it (``Clients``)."""
        out = self.serving.snapshot(recipe, series=series)
        for endpoint in out["endpoints"]:
            endpoint["uri"] = f"hoard://{APP_ID}/serving/{endpoint['recipe']}"
        if clients:
            views = self.clients.snapshot(recipe)
            for e in out["endpoints"]:
                e["clients"] = views.get(e["recipe"])
        return out

    def set_client_name(self, ip: str, name: str) -> dict[str, Any]:
        address = norm_ip(ip)
        if not address:
            raise SparkError("invalid", f"{ip!r} is not an IP address.", hint="Use the address the server's log shows, e.g. 192.0.2.7.")
        clean = " ".join(str(name or "").split())[:60]
        with self.settings._lock:                 # two names given at once are two names
            names = self.settings["client_names"]
            if clean:
                names[address] = clean
            else:
                names.pop(address, None)
            self.settings.update({"client_names": names})
        return self.clients.identity(address)

    # ------------------------------------------------------------------ views
    def overview(self, *, detail: bool = False) -> dict[str, Any]:
        self.cluster.touch()
        nodes = [self.cluster.node_view(n, detail=detail) for n in self.cluster.nodes.values()]
        deps = self.recipes.deployments(check=True)
        by_node: dict[str, list[dict[str, Any]]] = {}
        for d in deps:
            if d["state"] in ("running", "starting", "stopping", "failed"):
                for n in d["nodes"]:
                    by_node.setdefault(n, []).append({"recipe": d["recipe"], "title": d["title"], "state": d["state"], "role": "head" if n == d["head"] else "worker",
                                                      "served": d["served"] or [d["served_model_name"]], "base_url": d["base_url"]})
        detected = self.recipes.detected(deps)
        for x in detected:
            for n in x["nodes"]:
                by_node.setdefault(n, []).append({"recipe": x["recipe"], "title": x["title"], "state": "running" if x["up"] else "starting",
                                                  "role": "head" if n == x["node"] else "worker", "served": x["models"], "base_url": x["base_url"],
                                                  "detected": True})
        shop = self.workshop.outlook()
        for n in nodes:
            n["deployments"] = by_node.get(n["id"], [])
            n["mode"] = shop["modes"].get(n["id"], "")
            n["working"] = shop["working"].get(n["id"], [])                            # who works on a Spark without a model that nobody made a workshop
            n["reserved"] = self.workshop.reserved(self.cluster.node(n["id"]))         # why it never becomes a workshop, or None
        online = [n for n in nodes if n["online"]]
        mem_total = sum(n["memory"]["total"] for n in online)
        mem_used = sum(n["memory"]["used"] for n in online)
        return {
            "nodes": nodes,
            "cluster": {"online": len(online), "total": len(nodes), "memory_total": mem_total, "memory_used": mem_used,
                        "gpu_util": round(sum((n["gpu"]["util"] or 0) for n in online) / len(online), 1) if online else None,
                        "power_w": round(sum((n["gpu"]["power_w"] or 0) for n in online), 1) if online else None},
            "deployments": deps,
            "detected": detected,
            "serving": self.serving.summary(),
            "xid": self.xid.summary(),
            "alerts": self.alerts.summary(),
            "thermal": self.thermal.status(),
            "plans": self.plans.list(),
            "workshop": shop,
            "waits": self.house.waiting(),
            "jobs": self.jobs.list(state="active", limit=20),
            "events": self.recent_events(time.time() - 600)[-20:],
            "demo": self.world is not None,
        }

    def workshop_status(self) -> dict[str, Any]:
        """What each Spark is for, and the workshops that will open at a time."""
        return {**self.workshop.status(), "scheduled": [p for p in self.plans.list() if p["kind"] == "open"]}

    def history(self, node_id: str, minutes: int = 10) -> dict[str, Any]:
        node = self.cluster.node(node_id)
        since = time.time() - 60 * minutes
        return {"node": node.id, "samples": [s for s in node.history if s["t"] >= since]}

    def health(self) -> dict[str, Any]:
        return {"nodes": {n.id: n.online for n in self.cluster.nodes.values()}, "demo": self.world is not None,
                "running": [d["recipe"] for d in self.recipes.deployments(check=False) if d["state"] == "running"],
                "model_queue": {"listening": self.modelq.listening, "port": self.modelq.port or None, "error": self.modelq.error or None}}
