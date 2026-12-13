"""Request routing between replicas of the same model.

When the same model is served by more than one server (several Sparks, or a Spark and a llama.cpp/vLLM server on the PC), every
request should go to the replica that can answer it soonest. ``Router`` ranks the replicas of a model by what Prometheus already
measures: requests waiting and running (the server's ``/metrics``, read by ``Serving`` for the Sparks and here for the extra
servers), KV cache use, GPU use of the Sparks that run it, and the requests this router has in flight to it. A replica that does not
answer is left out for a while; if every replica is out, all of them are tried anyway.

The proxy (``api/router.py``) exposes one OpenAI-compatible base URL, ``<prometheus>/router/v1``, that forwards each request to the
best replica of the model it names and moves on to the next one when a replica cannot be reached. Extra replicas that are not Spark
recipes (a server on the PC) are declared in the setting ``router_extra``: ``[{name, base_url, models, served}]``.

With ``router_advertise`` = ``auto`` the endpoint catalog offers the router first for every model that has at least two replicas,
so Faustus and the family use it without changing anything; ``always`` offers it for every model, ``never`` never does."""

from __future__ import annotations

import re
import socket
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

from .serving import aggregate, compute_now, http_text, metrics_url, parse_metrics

DOWN_S = 30.0           # a replica that could not be reached is skipped this long
PROBE_S = 10.0          # extra replicas: /v1/models is checked at most this often
SCRAPE_S = 3.0          # extra replicas: /metrics read at most this often
AUTO_WORDS = {"", "auto", "default", "router"}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:48] or "model"


def score_of(p: dict[str, Any]) -> float:
    """Lower is better: a waiting request weighs three running ones; a full KV cache two; a busy GPU one and a half."""
    waiting = p.get("waiting") or 0
    running = p.get("running") or 0
    kv = (p.get("kv_pct") or 0) / 100.0
    gpu = (p.get("gpu_util") or 0) / 100.0
    return round(3.0 * waiting + running + (p.get("inflight") or 0) + 2.0 * kv + 1.5 * gpu, 3)


class Router:
    def __init__(self, catalog: Callable[[], dict[str, Any]], live: Callable[[str], Optional[dict[str, Any]]],
                 node_metrics: Callable[[str], Optional[dict[str, Any]]], settings: Any, *, port: int = 0,
                 getter: Callable[[str, float], tuple[int, str]] = http_text, clock: Callable[[], float] = time.time):
        self._catalog = catalog
        self._live = live
        self._node_metrics = node_metrics
        self.settings = settings
        self.port = port
        self.get = getter
        self.clock = clock
        self.transport: Any = None          # httpx transport for the proxy (tests swap in a mock)
        self._lock = threading.Lock()
        self._inflight: dict[str, int] = {}
        self._down: dict[str, dict[str, Any]] = {}
        self._stats: dict[str, dict[str, Any]] = {}
        self._decisions: deque[dict[str, Any]] = deque(maxlen=60)
        self._probe: dict[str, dict[str, Any]] = {}
        self._scrape: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ replicas
    def extras(self) -> list[dict[str, Any]]:
        out = []
        for raw in self.settings["router_extra"] or []:
            name = slug(raw.get("name"))
            out.append({"key": f"extra-{name}", "title": raw.get("name") or name, "base_url": str(raw.get("base_url") or "").rstrip("/"),
                        "models": [str(m) for m in raw.get("models") or [] if str(m).strip()], "served": str(raw.get("served") or ""),
                        "nodes": [], "head": "", "extra": True})
        return out

    def replicas(self, catalog: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
        """Every chat server that can take requests: the catalog's (recipes and detected servers) and the extra ones."""
        out = []
        for e in (catalog if catalog is not None else self._catalog()).get("endpoints", []):
            if e.get("router") or (e.get("kind") or "chat") != "chat":
                continue
            out.append({"key": e["recipe"], "title": e.get("title") or e["recipe"], "base_url": str(e.get("base_url") or "").rstrip("/"),
                        "models": list(e.get("models") or []), "served": "", "nodes": list(e.get("nodes") or []), "head": e.get("head") or "",
                        "default": bool(e.get("default")), "extra": False})
        return out + self.extras()

    def groups(self, replicas: Optional[list[dict[str, Any]]] = None) -> dict[str, list[dict[str, Any]]]:
        """model name (lowercase) -> its replicas. A replica answers to every name it lists."""
        out: dict[str, list[dict[str, Any]]] = {}
        for r in replicas if replicas is not None else self.replicas():
            for m in r["models"]:
                out.setdefault(m.lower(), []).append(r)
        return out

    # ------------------------------------------------------------------ pressure
    def _extra_up(self, r: dict[str, Any]) -> Optional[bool]:
        now = self.clock()
        p = self._probe.get(r["key"])
        if p and now - p["t"] < PROBE_S:
            return p["up"]
        code, _ = self.get(r["base_url"] + "/models", 2.0)
        self._probe[r["key"]] = {"t": now, "up": code == 200}
        return code == 200

    def _extra_now(self, r: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        c = self._scrape.get(r["key"])
        if c and now - c["t"] < SCRAPE_S:
            return c["now"]
        code, text = self.get(metrics_url(r["base_url"]), 2.0)
        sample = aggregate(parse_metrics(text)) if code == 200 else None
        view = compute_now([{**sample, "t": now}]) if sample else {}
        self._scrape[r["key"]] = {"t": now, "now": view}
        return view

    def pressure(self, r: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        out: dict[str, Any] = {"running": None, "waiting": None, "kv_pct": None, "gpu_util": None, "source": "none", "up": True}
        if r["extra"]:
            out["up"] = self._extra_up(r) is not False
            view = self._extra_now(r) if out["up"] else {}
            if view.get("running") is not None or view.get("waiting") is not None:
                out.update({k: view.get(k) for k in ("running", "waiting", "kv_pct")}, source="metrics")
        else:
            live = self._live(r["key"]) or {}
            if live.get("fresh"):
                out.update({k: live.get(k) for k in ("running", "waiting", "kv_pct")}, source="metrics")
            if live.get("ok") is False and not live.get("fresh"):
                out["metrics_error"] = live.get("error") or ""
            utils = [((self._node_metrics(n) or {}).get("gpu") or {}).get("util") for n in r["nodes"]]
            utils = [u for u in utils if isinstance(u, (int, float))]
            if utils:
                out["gpu_util"] = max(utils)
        with self._lock:
            out["inflight"] = self._inflight.get(r["key"], 0)
            down = self._down.get(r["key"])
        if down and down["until"] > now:
            out["up"] = False
            out["down_reason"] = down["error"]
            out["down_for_s"] = round(down["until"] - now, 1)
        return out

    @staticmethod
    def reasons(p: dict[str, Any]) -> str:
        if not p["up"]:
            return "no responde" + (f": {p['down_reason']}" if p.get("down_reason") else "")
        bits = []
        if p["waiting"] is not None:
            bits.append(f"{p['waiting']} en cola")
        if p["running"] is not None:
            bits.append(f"{p['running']} en curso")
        if p["inflight"]:
            bits.append(f"{p['inflight']} enviadas por el reparto")
        if p["kv_pct"] is not None:
            bits.append(f"KV {p['kv_pct']:.0f} %")
        if p["gpu_util"] is not None:
            bits.append(f"GPU {p['gpu_util']:.0f} %")
        return ", ".join(bits) or "sin métricas: solo cuenta lo enviado por el reparto"

    # ------------------------------------------------------------------ ranking
    def resolve_model(self, model: str, groups: dict[str, list[dict[str, Any]]], replicas: list[dict[str, Any]]) -> str:
        name = str(model or "").strip().lower()
        if name in groups or name not in AUTO_WORDS:
            return name
        first = next((r for r in replicas if r.get("default")), None) or next((r for r in replicas if not r["extra"]), None) \
            or (replicas[0] if replicas else None)
        return first["models"][0].lower() if first and first["models"] else name

    def rank(self, model: str = "") -> dict[str, Any]:
        replicas = self.replicas()
        groups = self.groups(replicas)
        name = self.resolve_model(model, groups, replicas)
        rows = []
        for r in groups.get(name, []):
            p = self.pressure(r)
            score = score_of(p)
            rows.append({"key": r["key"], "title": r["title"], "base_url": r["base_url"], "nodes": r["nodes"], "extra": r["extra"],
                         "served": r["served"] or next((m for m in r["models"] if m.lower() == name), name),
                         "up": p["up"], "score": score, "pressure": p, "why": self.reasons(p)})
        rows.sort(key=lambda x: (not x["up"], x["score"], x["extra"], x["key"]))
        best = next((x for x in rows if x["up"]), rows[0] if rows else None)
        return {"model": name, "asked": model, "replicas": len(rows), "candidates": rows, "best": best,
                "known_models": sorted(groups)}

    def pick(self, model: str = "") -> dict[str, Any]:
        """The best endpoint for a model now, with the ranking and the single router URL to use instead."""
        r = self.rank(model)
        base = self.base_url()
        return {**r, "router_url": base, "use": {"base_url": base, "model": r["model"]} if r["candidates"] else None,
                "hint": "" if r["candidates"] else "Ningún servidor sirve ese modelo; known_models lista los que hay."}

    # ------------------------------------------------------------------ bookkeeping of the proxy
    def started(self, key: str, model: str, rank: dict[str, Any], tried: list[str]) -> None:
        with self._lock:
            self._inflight[key] = self._inflight.get(key, 0) + 1
            st = self._stats.setdefault(key, {"sent": 0, "failed": 0, "last": None, "last_error": ""})
            st["sent"] += 1
            st["last"] = self.clock()
            chosen = next((c for c in rank["candidates"] if c["key"] == key), {})
            self._decisions.appendleft({"t": self.clock(), "model": model, "to": key, "score": chosen.get("score"), "why": chosen.get("why", ""),
                                        "skipped": tried, "options": len(rank["candidates"])})

    def finished(self, key: str) -> None:
        with self._lock:
            self._inflight[key] = max(0, self._inflight.get(key, 0) - 1)

    def failed(self, key: str, error: str) -> None:
        with self._lock:
            st = self._stats.setdefault(key, {"sent": 0, "failed": 0, "last": None, "last_error": ""})
            st["failed"] += 1
            st["last_error"] = error[:200]
            self._down[key] = {"until": self.clock() + DOWN_S, "error": error[:160]}

    def recovered(self, key: str) -> None:
        with self._lock:
            self._down.pop(key, None)

    def order(self, rank: dict[str, Any]) -> list[dict[str, Any]]:
        """The replicas to try, best first; the ones out of service go last (tried only when nothing else answers)."""
        up = [c for c in rank["candidates"] if c["up"]]
        return up + [c for c in rank["candidates"] if not c["up"]]

    # ------------------------------------------------------------------ what the catalog advertises
    def base_url(self) -> str:
        url = str(self.settings["router_public_url"] or "").strip().rstrip("/")
        if url:
            return url if url.endswith("/router/v1") else url + "/router/v1"
        return f"http://{self._local_address()}:{self.port}/router/v1"

    def _local_address(self) -> str:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("192.0.2.1", 9))        # no packet is sent: it only picks the interface of the default route
                return s.getsockname()[0]
            finally:
                s.close()
        except OSError:
            return "127.0.0.1"

    def advertised(self, catalog: dict[str, Any]) -> list[dict[str, Any]]:
        mode = self.settings["router_advertise"]
        if mode == "never":
            return []
        replicas = self.replicas(catalog)
        out = []
        for name, reps in sorted(self.groups(replicas).items()):
            if mode == "auto" and len(reps) < 2:
                continue
            nodes = sorted({n for r in reps for n in r["nodes"]})
            out.append({"recipe": f"router-{slug(name)}", "title": f"Reparto · {name} ({len(reps)} réplicas)", "base_url": self.base_url(),
                        "models": [name], "max_model_len": None, "nodes": nodes, "head": "", "engine": "router",
                        "default": any(r.get("default") for r in reps), "detected": False, "kind": "chat", "coexist": False,
                        "router": True, "replicas": [r["key"] for r in reps]})
        return out

    def catalog(self) -> dict[str, Any]:
        """The endpoint catalog with the router in front of the models it spreads (Faustus and the family read this)."""
        cat = self._catalog()
        routes = self.advertised(cat)
        if not routes:
            return cat
        routed = {k for r in routes for k in r["replicas"]}
        endpoints = []
        for e in cat["endpoints"]:
            endpoints.append({**e, "default": False} if e["recipe"] in routed and e.get("default") else e)
        chat = dict(cat["chat"])
        if routes[0]["default"] or chat.get("first") in routed:
            chat["first"] = routes[0]["recipe"]
        return {**cat, "endpoints": routes + endpoints, "chat": chat}

    def status(self) -> dict[str, Any]:
        cat = self._catalog()
        replicas = self.replicas(cat)
        models = [self.rank(name) for name in sorted(self.groups(replicas))]
        with self._lock:
            stats = {k: dict(v) for k, v in self._stats.items()}
            decisions = list(self._decisions)[:30]
        return {"router_url": self.base_url(), "advertise": self.settings["router_advertise"], "extra": self.settings["router_extra"],
                "advertised": [r["recipe"] for r in self.advertised(cat)], "models": models, "stats": stats, "decisions": decisions,
                "how": "Cada petición va a la réplica con menos puntos: 3 por petición en cola, 1 por petición en curso o enviada por el reparto, "
                       "hasta 2 por la caché KV llena y hasta 1,5 por la GPU ocupada. Una réplica que no responde se salta 30 s."}
