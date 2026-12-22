"""What Prometheus holds, shows and hands over to the rest of the family (``x-family.materials`` in the manifest): a Spark, a
recipe, a model being served, an incident and something scheduled or lent."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .errors import SparkError
from .hoard_link import fam_materials as fm

STATES = {"running": ("cargado", "loaded"), "starting": ("cargando", "loading"), "stopping": ("descargando", "unloading"), "failed": ("ha fallado", "failed"),
          "unknown": ("no contesta", "not answering")}
KINDS = {"load": ("Cargar", "Load"), "unload": ("Descargar", "Unload")}


def _mark(*parts: Any) -> str:
    return "r-" + hashlib.sha1(json.dumps(parts, ensure_ascii=False, default=str, sort_keys=True).encode()).hexdigest()[:16]


def _day(ts: Any) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""


def _gb(value: Any) -> str:
    return f"{value / 1024 ** 3:.0f} GB" if value else ""


class Reader:
    def __init__(self, app: Any):
        self.app = app

    @property
    def svc(self) -> Any:
        return self.app.state.services

    # ------------------------------------------------------------------ things
    def _mtime(self, path: Any) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return self.app.state.started

    def nodes(self) -> list[dict[str, Any]]:
        when, lent = self._mtime(self.svc.config.settings_path), self.svc.plans.lent()
        return [fm.thing("node", n.id, n.conf["name"], updated=when, revision=_mark(n.conf, bool(n.online), lent.get(n.id)),
                         summary="prestada" if n.id in lent else "encendida" if n.online else "sin respuesta") for n in self.svc.cluster.nodes.values()]

    def recipes(self) -> list[dict[str, Any]]:
        states = {k: v.get("state") for k, v in self.svc.recipes.state.items()}
        out = []
        for r in self.svc.recipes.list():
            if "invalid" in r:
                continue
            folder = self.svc.recipes.folder / r["name"]
            said = [", ".join(self.svc._node_name(n) for n in r["nodes"]), (STATES.get(states.get(r["name"]) or "") or ("",))[0]]
            out.append(fm.thing("recipe", r["name"], r["title"], updated=max(self._mtime(folder / f) for f in ("recipe.json", r["scripts"]["start"])),
                                summary=", ".join(x for x in said if x), revision=_mark(self.source(r["name"]))))
        return out

    def serving(self) -> list[dict[str, Any]]:
        out = []
        for e in self.svc.serving.snapshot(None, series=False)["endpoints"]:
            st = self.svc.recipes.state.get(e["recipe"]) or {}
            out.append(fm.thing("serving", e["recipe"], e["title"], updated=st.get("ready_at") or self.app.state.started, summary=", ".join(e.get("models") or []),
                                revision=_mark(e.get("base_url"), e.get("models"), st.get("ready_at"))))
        return out

    def incidents(self) -> list[dict[str, Any]]:
        out = []
        for i in self.svc.alerts.snapshot(hours=24 * 730, limit=500)["incidents"]:
            review = i.get("review") or {}
            out.append(fm.thing("incident", i["id"], i["name"], created=i["started"], updated=max(i.get("ended") or i["started"], review.get("updated") or 0),
                                summary=_day(i["started"]) + ("" if i.get("ended") else ", sigue abierta"), revision=_mark(i.get("ended"), review)))
        return out

    def plans(self) -> list[dict[str, Any]]:
        return [fm.thing("plan", p["id"], self.plan_title(p), created=p["created"], updated=p["updated"], summary=", ".join(x for x in (_day(p["at"]), p.get("reason")) if x),
                         revision=_mark(p["state"], p["at"], p.get("until"))) for p in self.svc.plans.list()]

    @staticmethod
    def plan_title(p: dict[str, Any], lang: int = 0) -> str:
        if p["kind"] == "lend":
            return ", ".join(p["node_names"]) + (" (prestada)", " (lent)")[lang]
        return f"{KINDS[p['kind']][lang]} {p['titles'].get(p['recipe'], p['recipe'])}"

    def things(self, q: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for kind, rows in (("node", self.nodes), ("recipe", self.recipes), ("serving", self.serving), ("incident", self.incidents), ("plan", self.plans)):
            if q.wants(kind):
                out += [t for t in rows() if not q.id or t["id"] == q.id]
        return out

    # ------------------------------------------------------------------ preview
    def source(self, name: str) -> dict[str, Any]:
        """A recipe as it is on disk: its recipe.json and the text of its scripts."""
        folder = self.svc.recipes.folder / name
        raw = json.loads((folder / "recipe.json").read_text(encoding="utf-8"))
        return {**raw, "scripts_text": {p.name: p.read_text(encoding="utf-8", errors="replace") for p in sorted(folder.glob("*.sh"))}}

    def preview(self, ref: Any) -> Any:
        try:
            return getattr(self, "_see_" + ref.kind)(ref.id)
        except (SparkError, OSError, KeyError, StopIteration):
            return None

    def _see_node(self, ident: str) -> Any:
        node = self.svc.cluster.node(ident)
        v = self.svc.cluster.node_view(node, detail=False)
        gpu, mem, lent = v.get("gpu") or {}, v.get("memory") or {}, self.svc.plans.lent([node.id]).get(node.id)
        loaded = [d["title"] for d in self.svc.recipes.deployments(check=False) if node.id in d["nodes"] and d["state"] == "running"]
        rows = [(("Estado", "Status"), "Encendida" if node.online else node.error or "Sin respuesta"), (("Prestada", "Lent"), (lent or {}).get("reason") or ("Sí" if lent else "")),
                (("Modelos", "Models"), ", ".join(loaded))]
        if node.online:
            rows += [(("GPU", "GPU"), f"{gpu.get('util') or 0:.0f} %, {gpu.get('temp_c') or 0:.0f} °C, {gpu.get('power_w') or 0:.0f} W"),
                     (("Memoria", "Memory"), f"{_gb(mem.get('used'))} / {_gb(mem.get('total'))}"),
                     *[(("Disco " + d["path"], "Disk " + d["path"]), f"{_gb(d['free'])} libres de {_gb(d['total'])}") for d in (v.get("disks") or [])[:2]]]
        return [fm.facts(rows)]

    def _see_recipe(self, name: str) -> Any:
        r, src = self.svc.recipes.load(name), self.source(name)
        return [fm.facts([(("Sparks", "Sparks"), ", ".join(self.svc._node_name(n) for n in r["nodes"])), (("Modelo", "Model"), r["model"]), (("Nombre servido", "Served name"), r["served_model_name"]),
                          (("Contexto", "Context"), f"{r['max_model_len']:,}".replace(",", ".") if r["max_model_len"] else ""), (("Memoria por Spark", "Memory per Spark"), f"{r['memory_gb']} GB" if r["memory_gb"] else ""),
                          (("Motor", "Engine"), r["engine"])]),
                *([fm.text(r["description"])] if r["description"] else []), fm.code(src["scripts_text"].get(r["scripts"]["start"], ""), "bash")]

    def _see_serving(self, name: str) -> Any:
        e = next(x for x in self.svc.serving.snapshot(name, series=False)["endpoints"] if x["recipe"] == name)
        now = e.get("now") or {}
        return [fm.facts([(("Modelo", "Model"), ", ".join(e.get("models") or [])), (("Dirección", "Address"), e.get("base_url")),
                          (("Velocidad", "Speed"), f"{now['decode_tps']:.0f} tok/s" if now.get("decode_tps") is not None else ""),
                          (("Peticiones", "Requests"), now.get("running")), (("En cola", "Queued"), now.get("waiting"))])]

    def _see_incident(self, ident: str) -> Any:
        i = self.svc.alerts.get(ident)
        review = i.get("review") or {}
        return [fm.facts([(("Empezó", "Started"), _day(i["started"])), (("Acabó", "Ended"), _day(i.get("ended")) or "Sigue abierta"), (("Revisada", "Reviewed"), "Sí" if review.get("reviewed") else "No"),
                          (("Qué falló", "Failure"), i.get("error"))]), *([fm.text(review["note"])] if review.get("note") else [])]

    def _see_plan(self, ident: str) -> Any:
        p = self.svc.plans.get(ident)
        return [fm.facts([(("Cuándo", "When"), _day(p["at"])), (("Hasta", "Until"), _day(p.get("until"))), (("Sparks", "Sparks"), ", ".join(p["node_names"])), (("Para", "For"), p.get("reason")),
                          (("Lo pide", "Asked by"), p.get("by")), (("Después se carga", "Then loads"), ", ".join(p["titles"].get(r, r) for r in p.get("restore") or [])), (("Aviso", "Problem"), p.get("error"))])]

    # ------------------------------------------------------------------ material
    def material(self, ref: Any, type_: str) -> Any:
        try:
            return getattr(self, "_give_" + ref.kind)(ref.id, type_)
        except (SparkError, OSError, KeyError, StopIteration):
            return None

    def _give_node(self, ident: str, type_: str) -> Any:
        node = self.svc.cluster.node(ident)
        if type_ == "table/csv":
            self.svc.metrics.flush()
            h = self.svc.metrics.query([node.id], 24.0)
            cols = [k for k in ("gpu", "mem", "temp", "power") if k in h["nodes"][node.id]]
            lines = [",".join(["time", *cols])] + [",".join([datetime.fromtimestamp(t).isoformat(), *("" if h["nodes"][node.id][k][i] is None else str(h["nodes"][node.id][k][i]) for k in cols)])
                                                   for i, t in enumerate(h["t"])]
            return fm.content("\r\n".join(lines) + "\r\n", "table/csv")
        v = self.svc.cluster.node_view(node, detail=False)
        return fm.data({"title": node.conf["name"], "id": node.id, **{k: v.get(k) for k in ("online", "hostname", "gpu", "memory", "disks", "uptime_s")}})

    def _give_recipe(self, name: str, type_: str) -> Any:
        r, src = self.svc.recipes.load(name), self.source(name)
        if type_ == "text/markdown":
            parts = [f"# {r['title']}", "", r["description"], "", "```json", json.dumps({k: v for k, v in src.items() if k != "scripts_text"}, indent=2, ensure_ascii=False), "```"]
            for fname, text in src["scripts_text"].items():
                parts += ["", f"## {fname}", "", "```bash", text.rstrip(), "```"]
            return fm.content("\n".join(parts) + "\n")
        return fm.data({"title": r["title"], "recipe": name, **src})

    def _give_serving(self, name: str, type_: str) -> Any:
        e = next(x for x in self.svc.serving.snapshot(name, series=False)["endpoints"] if x["recipe"] == name)
        return fm.url(e["base_url"]) if type_ == "link/url" else fm.data({"title": e["title"], "url": e["base_url"], "models": e.get("models"), "engine": e.get("engine"), "now": e.get("now")})

    def _give_incident(self, ident: str, type_: str) -> Any:
        i = self.svc.alerts.get(ident)
        review = i.get("review") or {}
        lines = [f"# {i['name']}", "", f"- Empezó: {_day(i['started'])}", f"- Acabó: {_day(i.get('ended')) or 'sigue abierta'}", *([f"- Qué falló: {i['error']}"] if i.get("error") else []),
                 *(["", "## Nota", "", review["note"]] if review.get("note") else [])]
        return fm.content("\n".join(lines) + "\n")

    def _give_plan(self, ident: str, type_: str) -> Any:
        p = self.svc.plans.get(ident)
        if type_ == "deadline/ics":
            stamp = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%dT%H%M%SZ")  # noqa: E731
            text = lambda s: str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")  # noqa: E731
            end = p.get("until") or p["at"] + timedelta(minutes=30).total_seconds()
            return fm.content("\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Prometheus//Plans//ES", "BEGIN:VEVENT", f"UID:{p['id']}@prometheus", f"DTSTAMP:{stamp(time.time())}",
                                           f"DTSTART:{stamp(p['at'])}", f"DTEND:{stamp(end)}", f"SUMMARY:{text(self.plan_title(p))}", f"DESCRIPTION:{text(p.get('reason') or '')}",
                                           "END:VEVENT", "END:VCALENDAR", ""]), "deadline/ics")
        return fm.data({"title": self.plan_title(p), "start": datetime.fromtimestamp(p["at"]).isoformat(), "end": datetime.fromtimestamp(p["until"]).isoformat() if p.get("until") else None,
                        "notes": p.get("reason"), "nodes": p["node_names"]})


def install(app: Any) -> Reader:
    reader = Reader(app)
    app.state.started = time.time()
    fm.install_fastapi(app, "prometheus", things=reader.things, preview=reader.preview, material=reader.material)
    return reader
