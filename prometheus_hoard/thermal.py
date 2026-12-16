"""Heat watch: what the GPU temperature of every Spark allows right now, as one answer a long run can ask for before it starts more work.

The rule has three temperatures (settings ``thermal_resume_c``, ``thermal_slow_c`` and ``thermal_pause_c``):

* ``go``: every Spark is below ``slow``. Keep the pace.
* ``slow``: a Spark reached ``slow`` (or its GPU reports that it lowers its clocks because of heat). Drop to one piece of work at a time.
* ``pause``: a Spark reached ``pause``. Start nothing, let the running work end and tell a person.

A level rises with two readings in a row at or above its temperature, so one stray sample changes nothing. It falls only after every reading of the
last ``COOL_S`` seconds is low enough: from ``pause`` to ``slow`` under ``slow``, and from ``slow`` to ``go`` at ``resume`` or less. The readings are the
ones the poller already takes; this module asks the Sparks for nothing and stops nothing by itself."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Iterable, Optional

LEVELS = ("go", "slow", "pause")
COOL_S = 120.0
STALE_S = 90.0


class Thermal:
    def __init__(self, cluster: Any, rule: Callable[[], dict[str, Any]], *, alerts: Any = None, clock: Callable[[], float] = time.time):
        self.cluster = cluster
        self.rule = rule
        self.alerts = alerts
        self.clock = clock
        self._lock = threading.Lock()
        self._state: dict[str, dict[str, Any]] = {}      # Spark id -> {level, since}

    # ------------------------------------------------------------------ one Spark
    def _next(self, level: str, temps: list[tuple[float, float]], throttled: bool, rule: dict[str, Any], now: float) -> str:
        last = [temp for _t, temp in temps[-2:]]
        low = min(last) if len(last) == 2 else (last[0] if last else None)
        if low is not None and low >= rule["pause_c"]:
            return "pause"
        if level != "pause" and ((low is not None and low >= rule["slow_c"]) or throttled):
            return "slow"
        recent = [temp for t, temp in temps if t >= now - COOL_S]
        covered = bool(temps) and temps[0][0] <= now - COOL_S * 0.8      # the readings must span the cooling time, not just start after a restart
        if level == "pause":
            return "slow" if recent and covered and max(recent) < rule["slow_c"] else "pause"
        if level == "slow":
            return "go" if recent and covered and max(recent) <= rule["resume_c"] and not throttled else "slow"
        return "go"

    def read(self, node: Any, rule: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        rule = rule or self.rule()
        now = self.clock()
        temps = [(s["t"], float(s["temp"])) for s in list(node.history) if s.get("temp") is not None]
        gpu = ((node.metrics or {}).get("gpu") or {}) if node.online else {}
        fresh = node.online and bool(temps) and now - temps[-1][0] <= STALE_S
        out = {"id": node.id, "name": node.conf["name"], "online": node.online, "temp_c": temps[-1][1] if fresh else None, "throttled": gpu.get("thermal_throttle"),
               "power_w": gpu.get("power_w"), "util": gpu.get("util"), "peak_10min_c": max((x for t, x in temps if t >= now - 600), default=None)}
        with self._lock:
            held = self._state.setdefault(node.id, {"level": "go", "since": None})
            if fresh:
                level = self._next(held["level"], temps, bool(gpu.get("thermal_throttle")), rule, now)
                if level != held["level"]:
                    held.update(level=level, since=round(now, 1))
            out.update(level=held["level"] if fresh else "unknown", since=held["since"])
        return out

    # ------------------------------------------------------------------ the answer
    def status(self, nodes: Optional[Iterable[str]] = None) -> dict[str, Any]:
        """The advice for all the Sparks in use, or only for ``nodes`` (the ones a run works on)."""
        rule = self.rule()
        chosen = [self.cluster.node(n) for n in dict.fromkeys(nodes)] if nodes else self.cluster.enabled()
        sparks = [self.read(n, rule) for n in chosen]
        known = [s for s in sparks if s["level"] != "unknown"]
        advice = max((s["level"] for s in known), key=LEVELS.index, default="unknown")
        hottest = max(known, key=lambda s: s["temp_c"], default=None)
        return {"advice": advice, "hottest": hottest and {"id": hottest["id"], "name": hottest["name"], "temp_c": hottest["temp_c"]},
                "because": [s["id"] for s in known if s["level"] == advice] if advice != "go" else [], "unknown": [s["id"] for s in sparks if s["level"] == "unknown"],
                "rule": rule, "cool_s": COOL_S, "sparks": sparks, "now": round(self.clock(), 1),
                "meaning": {"go": "Keep the pace.", "slow": "One piece of work at a time until it cools.", "pause": "Start nothing until it cools and tell a person.",
                            "unknown": "No recent temperature: do not raise the pace."}[advice]}

    def check(self) -> None:
        """From the housekeeping thread: keep the levels up to date and the heat incidents open or closed."""
        rule = self.rule()
        for node in self.cluster.enabled():
            reading = self.read(node, rule)
            if reading["level"] != "unknown" and self.alerts is not None:
                self.alerts.heat(reading, rule)
