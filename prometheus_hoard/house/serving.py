"""The model: which one has to be answering, asking it for real, and loading it again when it hangs, writes nonsense or did not survive a power cut."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

from ..errors import SparkError
from ..recovery import Deferred
from .words import t

log = logging.getLogger("prometheus.house")
MODEL_WAITS = (0.0, 900.0, 2700.0)
REST_S, REST_MAX_S = 480.0, 2400.0


class Serving:
    def _recipe_nodes(self, recipe: str) -> list[str]:
        try:
            return self.s.recipes.load(recipe)["nodes"]
        except SparkError:
            return []

    def _model_runs(self, recipe: str) -> bool:
        return (self.s.recipes.state.get(recipe) or {}).get("state") == "running"

    def wanted(self) -> tuple[Optional[str], str]:
        """The recipe that has to be answering now, or None and why: ``busy`` (being loaded, moved or in the workshop), ``none`` (nobody wants one)."""
        out, state = self.s.workshop.outlook(), self.s.recipes.state
        if {"model", "load"} & self._busy.keys() or out["changing"]:
            return None, "busy"
        for name, st in list(state.items()):
            kept = (self.data["wanted"] or {}).get("recipe")
            if st.get("state") == "running" and kept != name and (state.get(kept) or {}).get("state") != "running":      # with two loaded, the first one stays the one watched
                r = next((x for x in self.s.recipes.list() if x["name"] == name and "invalid" not in x), None)
                if r and r["kind"] == "chat" and not r["coexist"]:
                    self.data["wanted"] = {"recipe": name, "since": self.clock()}
                    self._ask_at = 0.0
        want = self.data["wanted"]
        if not want:
            return None, "none"
        now_state = (state.get(want["recipe"]) or {}).get("state")
        if now_state in ("starting", "stopping") or any(out["modes"].get(n) in ("workshop", "preparing", "closing", "loading", "unloading") for n in self._recipe_nodes(want["recipe"])):
            return None, "busy"
        if now_state in ("stopped", None) and not self.data.get("resting"):
            self.data["wanted"] = None                          # somebody unloaded it: that is what they wanted
            self.forget("model")
            return None, "none"
        return want["recipe"], ""

    def _model(self, now: float) -> None:
        back = self.s.workshop.outlook().get("returns") or {}
        gave_up = int(back.get("tries") or 0) >= 3 and not back.get("next_try")          # the workshop could not bring it back
        self.observe("workshop", gave_up, now, kind="model", confirm=2, good=1, waits=(1800.0, 3600.0), settle_s=1800.0, repair=lambda: self.s.workshop.bring_back("house") and None,
                     tell=lambda tr: self._model_words(tr, str(back.get("recipe") or "")))
        name, why = self.wanted()
        if not name:
            if why == "none":
                self.observe("model", False, now, kind="model", good=1)
            return
        if any(not self.s.cluster.node(n).online for n in self._recipe_nodes(name)):        # it cannot run without all its Sparks; their own trouble says so
            return
        resting = self.data.get("resting")
        if resting and "load" not in self._busy:                                         # this app was closed in the middle of a rest
            self.data["resting"] = None
            self.observe("model", True, now, kind="model", name=name, confirm=1, how="silent", waits=MODEL_WAITS, repair=lambda: self.reload(name), tell=lambda tr: self._model_words(tr, name))
            return
        if now - self._ask_at < (60.0 if "model" in self.data["troubles"] else 60.0 * self.opt("ask_min")) or "ask" in self._busy:
            return
        self._ask_at, self._busy["ask"] = now, {"since": now}

        def work() -> None:
            try:
                r = self.s.recipes.load(name)
                self.answer(name, self.doctor.look(self.s.recipes.base_url(r) + r["api_path"], r["served_model_name"]))
            except Exception as exc:  # noqa: BLE001
                log.warning("house: asking the model: %s", exc)
            finally:
                self._busy.pop("ask", None)

        threading.Thread(target=work, name="house-ask", daemon=True).start()

    def answer(self, name: str, seen: dict[str, Any]) -> None:
        now = self.clock()
        with self._lock:
            tally = self.data["asks"].setdefault(time.strftime("%Y-%m-%d", time.localtime(now)), {"ok": 0, "bad": 0, "busy": 0, "seconds": 0.0})
            tally[seen["state"]] += 1
            tally["seconds"] += float(seen.get("seconds") or 0) if seen["state"] == "ok" else 0
            for old in sorted(self.data["asks"])[:-45]:
                self.data["asks"].pop(old)
            self.data["asked"] = {"at": now, "recipe": name, "state": seen["state"], "kind": seen["kind"], "seconds": seen.get("seconds"), "error": seen.get("error") or "",
                                  "text": (seen["asks"][-1].get("text") or "")[:120] if seen.get("asks") else ""}
        self.observe("model", None if seen["state"] == "busy" else seen["state"] == "bad", now, kind="model", name=name, detail=str(seen.get("error") or ""), how=seen["kind"], confirm=1, good=1,
                     waits=MODEL_WAITS, settle_s=60.0, repair=lambda: self.reload(name), tell=lambda tr: self._model_words(tr, name))
        if seen["state"] == "ok":
            for h in self.data["log"]:
                if h["kind"] == "cut" and not h.get("ended"):
                    h["ended"] = now

    def reload(self, name: str) -> dict[str, Any]:
        """Unload and load the same recipe, and ask it something. With a Hub around, only when nobody holds the model."""
        if "load" in self._busy:
            raise SparkError("busy", "The model is already being loaded.")
        self._busy["load"] = {"since": self.clock(), "what": t("Se está cargando", "Loading")}
        try:
            try:
                with self.s.recovery.coordinate(name):
                    return self._load(name)
            except Deferred as exc:
                if self.hub is not None and self.hub.hub_available():
                    return {"ok": True, "again": 300, "why": str(exc)}      # somebody works on it on purpose
                return self._load(name)
        finally:
            self._busy.pop("load", None)
            self._ask_at = 0.0

    def _load(self, name: str) -> dict[str, Any]:
        recipes = self.s.recipes
        if (recipes.state.get(name) or {}).get("state") in ("running", "failed"):
            recipes.restart(name, wait=True)
        if not self._model_runs(name):
            for node_id in self._recipe_nodes(name):              # what was running there a moment ago must not look like somebody else's server
                self.s.cluster.probe(self.s.cluster.node(node_id))
            recipes.start(name, stop_conflicts=True, wait=True)
        if not self._model_runs(name):
            raise SparkError("remote_failed", str((recipes.state.get(name) or {}).get("message") or "It did not load."))
        r = recipes.load(name)
        seen = self.doctor.look(recipes.base_url(r) + r["api_path"], r["served_model_name"], tries=2)
        if seen["state"] == "bad":
            raise SparkError("remote_failed", f"It loads but does not answer well: {seen.get('error') or seen['kind']}")
        return {"ok": True}

    def rest(self, node_id: str) -> dict[str, Any]:
        """The model is unloaded until that Spark is cool, and comes back."""
        name = self.data["wanted"]["recipe"]
        if "load" in self._busy:
            return {"ok": True, "again": 120}
        self._busy["load"] = {"since": self.clock(), "what": t("Descansa por calor", "Resting from the heat")}
        self.data["resting"] = {"recipe": name, "node": node_id, "since": self.clock()}
        self._save()
        try:
            self.s.recipes.stop(name, wait=True)
            started, limit = self.clock(), float(self.s.settings["thermal_resume_c"]) - 12
            while not self._stop.is_set() and self.clock() - started < REST_MAX_S:
                self.sleep(30)
                temp = next((r["temp_c"] for r in self.s.thermal.status([node_id])["sparks"]), None)
                if self.clock() - started >= REST_S and temp is not None and temp <= limit:
                    break
            if self._stop.is_set():
                return {"ok": True}                              # ``resting`` stays written: the next start loads it
            res = self._load(name)
            self.data["resting"] = None
            return res
        finally:
            self._busy.pop("load", None)

    def _model_words(self, tr: dict[str, Any], name: str) -> dict[str, Any]:
        how = {"garbage": t("Escribe sin sentido", "It writes nonsense"), "silent": t("Se queda colgado", "It hangs"), "wrong": t("Contesta mal a preguntas sencillas", "It fails simple questions")}.get(
            tr.get("how") or "", t("No contesta", "It does not answer"))
        why, n = (tr.get("result") or tr.get("detail") or "")[:140], tr["tries"]
        return {"title": t("El modelo no vuelve", "The model does not come back"),
                "body": t(f"{how['es']}. Cargado {n} veces sin éxito" + (f": {why}" if why else "."), f"{how['en']}. Loaded {n} times without luck" + (f": {why}" if why else ".")),
                "actions": [{"id": "reload", "label": t("Volver a cargarlo", "Load it again"), "do": "reload", "args": {"recipe": name}},
                            {"id": "leave", "label": t("Dejarlo parado", "Leave it unloaded"), "do": "leave", "args": {}}]}
