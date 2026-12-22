"""What is done once a day (the copy with its proof, the sizes, the line for the phone) and the programs left on each Spark: the brake and the lookouts."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

from ..errors import SparkError
from ..hoard_link.atomic import write_json_atomic
from .checks import short
from .copies import PLACE
from .words import DAYS, happened, hour, join, pick, t

log = logging.getLogger("prometheus.house")
PULSE_FAR_S = 300.0
PLACE_DIR = Path(PLACE).expanduser()
FOLDER = Path(__file__).resolve().parent


class Night:
    @staticmethod
    def _due(clock_text: str, last: float, now: float) -> bool:
        """Whether that time of the day has gone by since ``last``; a night the machine was off is made up for when it is back."""
        h, m = (int(x) for x in clock_text.split(":"))
        d = time.localtime(now)
        at = time.mktime((d.tm_year, d.tm_mon, d.tm_mday, h, m, 0, 0, 0, -1))
        if at > now:
            at = time.mktime((d.tm_year, d.tm_mon, d.tm_mday - 1, h, m, 0, 0, 0, -1))
        return last < at

    # ------------------------------------------------------------------ the copy
    def _nightly(self, now: float) -> None:
        copy, sources = self.data["copy"], self.copies.sources()
        if not self.opt("copy") or not sources:
            return
        good = float(copy.get("good") or self.data["since"])
        if not self.held(now) and not {"copy", "load"} & self._busy.keys() and now - float(copy.get("tried") or 0) > 3600 and self._due(self.opt("copy_at"), good, now):
            self.copy_now(whole=time.localtime(now).tm_wday == 6)
        rows = (copy.get("last") or {}).get("apps") or []
        failed = next((a for a in rows if not a.get("ok")), None)
        self.observe("copy", now - good > 50 * 3600, now, kind="copy", confirm=1, good=1,
                     tell=lambda tr: {"title": t("Llevas dos noches sin copia", "Two nights without a copy"),
                                      "body": t(f"{short(failed['title'])}: {failed.get('error') or 'no se puede restaurar'}"[:200] if failed else "Ninguna Spark ha podido guardarla.",
                                                f"{short(failed['title'])}: {failed.get('error') or 'it cannot be restored'}"[:200] if failed else "No Spark could keep it."),
                                      "actions": [{"id": "copy", "label": t("Copiar ahora", "Copy now"), "do": "copy", "args": {}}]})
        for a in rows:
            hurt = a.get("hurt") or []
            self.observe(f"hurt:{a['app']}", bool(hurt), now, kind="damaged", name=short(a["title"]), confirm=1, good=1, quiet=True, tell=lambda tr, a=a, hurt=hurt: self._hurt_words(a, hurt))

    def _hurt_words(self, a: dict[str, Any], parts: list[str]) -> dict[str, Any]:
        copy, name = self.last_good(a["app"], sound=True), short(a["title"])
        made = hour(copy["made"], self.clock()) if copy else None
        return {"title": t(f"Una base de datos de {name} está dañada", f"A database of {name} is damaged"),
                "body": t(f"{join(parts, 'es')}." + (f" Hay una copia buena, hecha {made['es']}." if made else " No hay ninguna copia buena anterior."),
                          f"{join(parts, 'en')}." + (f" There is a good copy, made {made['en']}." if made else " There is no good copy before it.")),
                "actions": [{"id": "restore", "label": t("Recuperar la copia", "Bring the copy back"), "do": "restore", "args": {"app": a["app"], "stamp": copy["stamp"], "only": parts},
                             "ask": t(f"Solo se cambia {join(parts, 'es')}. Lo de ahora se guarda aparte.", f"Only {join(parts, 'en')} changes. What there is now is set aside.")}] if copy else []}

    def copy_now(self, *, app: str = "", whole: bool = False) -> dict[str, Any]:
        """Tonight's copy, now. It runs as a job of this app; the answer is that job."""
        if "copy" in self._busy:
            raise SparkError("busy", "A copy is already running.")
        copy, sources = self.data["copy"], self.copies.sources()
        if not sources:
            raise SparkError("not_found", "No app of the family lives on a Spark now: there is nothing to copy.")
        self._busy["copy"], copy["tried"] = {"since": self.clock()}, self.clock()

        def work(job: Any) -> None:
            try:
                res = self.copies.run(app=app, used=copy.get("keeper") or "", whole=whole, tell=lambda line: job.report(None, line), stop=lambda: job.cancelled)
                if app and copy.get("last"):
                    res["apps"] = [r for r in copy["last"]["apps"] if r["app"] != app] + res["apps"]
                    res["ok"] = all(r["ok"] for r in res["apps"])
                copy.update(last=res, keeper=res.get("keeper") or copy.get("keeper") or "")
                if res["ok"] and len(res["apps"]) >= len(sources):
                    copy["good"] = res["at"]
                self._list = None
                if not app:
                    self._after_copy()
                if not res["ok"]:
                    raise SparkError("remote_failed", "; ".join(f"{r['title']}: {r.get('error') or 'the proof failed'}" for r in res["apps"] if not r["ok"])[:400])
            finally:
                self._busy.pop("copy", None)
                self._save()

        return self.s.jobs.start_local(sources[0]["node"], work, kind="copy-night", title="Copia de los datos")

    def _after_copy(self) -> None:
        for node_id in [n for n in self.looks if self._lives(n)]:
            try:
                nights = self.data["sizes"].setdefault(node_id, [])
                nights.append({"at": self.clock(), "rows": self.helper(node_id, "sizes", timeout=400)["rows"]})
                del nights[:-3]
            except SparkError as exc:
                log.info("sizes of %s: %s", node_id, exc.message)
        if self.data["lookouts"]:
            try:
                self.install()                                   # the phone may have renewed its subscription
            except SparkError as exc:
                log.info("lookouts: %s", exc.message)

    def copy_list(self, fresh: bool = False) -> dict[str, Any]:
        if self._list is None or fresh:
            try:
                self._list = self.copies.listing(self.data["copy"].get("keeper") or "")
            except SparkError as exc:
                return {"keeper": "", "copies": [], "bytes": 0, "error": exc.message}
        return self._list

    def last_good(self, app: str, *, sound: bool = False) -> Optional[dict[str, Any]]:
        return next((c for c in self.copy_list()["copies"] if c["app"] == app and (c.get("proof") or {}).get("ok") and not (sound and c.get("hurt"))), None)

    def restore(self, app: str, stamp: str = "", only: Optional[list[str]] = None) -> dict[str, Any]:
        copy = next((c for c in self.copy_list(True)["copies"] if c["app"] == app and (not stamp or c["stamp"] == stamp)), None)
        if not copy:
            raise SparkError("not_found", f"There is no copy of {app}" + (f" from {stamp}." if stamp else "."), hint="house_copies lists them.")
        if "copy" in self._busy:
            raise SparkError("busy", "A copy is running; try when it ends.")
        source = self.copies.source(app)
        keys = ("copy", f"app:{source['node']}/{source['unit']}")
        self._busy.update({k: {"since": self.clock()} for k in keys})

        def healthy(s: dict[str, Any]) -> bool:
            for _ in range(40):
                self.sleep(5)
                got = next((x for x in self.helper(s["node"], "look", timeout=90, known={s["unit"]: {"port": s["port"]}})["services"] if x["id"] == s["unit"]), None)
                if got and got["state"] == "active" and (got.get("health") or {}).get("code") == 200:
                    return True
            return False

        def work(job: Any) -> None:
            try:
                res = self.copies.restore(app, copy["stamp"], used=self.data["copy"].get("keeper") or "", only=only, healthy=healthy, tell=lambda line: job.report(None, line),
                                          mend=lambda s, what: self.helper(s["node"], "mend", what=what, unit=s["unit"], timeout=130))
                self.write("restored", app, short(source["title"]), self.clock(), ended=self.clock(), minor=True, stamp=copy["stamp"], made=copy["made"], parts=res["parts"], aside=res["aside"])
                for a in (self.data["copy"].get("last") or {}).get("apps") or []:       # that damage is gone; tonight's copy says so for good
                    if a["app"] == app:
                        a["hurt"] = [p for p in a.get("hurt") or [] if p not in res["parts"] and res["parts"] != source["data"]]
                job.report(1.0, "Hecho. Lo de antes está en " + ", ".join(res["aside"]))
            finally:
                for k in keys:
                    self._busy.pop(k, None)
                self._save()

        return self.s.jobs.start_local(source["node"], work, kind="restore", title=f"{short(source['title'])}: volver a la copia")

    # ------------------------------------------------------------------ the line of the day
    def _report(self, now: float) -> None:
        when, last = self.opt("report"), float(self.data["report"].get("at") or 0)
        if when == "never" or (when == "away" and not self.away()) or self.held(now) or not self._due(self.opt("report_at"), last, now):
            return
        line = self.line(since=last)
        res = self.phone.send(pick(line["title"], self.lang()), pick(line["text"], self.lang()), self.url(), key="today", urgency="normal")
        if res["ok"] or not res.get("offline"):                  # without internet it waits for it
            self.data["report"] = {"at": now, "line": line, "ok": res["ok"]}

    def line(self, since: float = 0.0) -> dict[str, Any]:
        """One line: what is pending first, then what happened and was put right; if there was nothing, that all is well. The two proofs that matter close it."""
        now = self.clock()
        since = since or now - 86400
        rows = [h for h in self.data["log"] if h.get("ended") and h["ended"] >= since and not h.get("quiet") and not h.get("minor")]
        for cut in [h for h in rows if h["kind"] == "cut"]:       # what a power cut brought down with it is not news on its own
            rows = [h for h in rows if h is cut or not cut["t"] - 300 <= h["t"] <= cut["ended"] + 300]
        waiting = [n for n in self.data["notices"] if not n.get("closed")]
        asked, good, d = self.data.get("asked") or {}, self.data["copy"].get("good"), time.localtime(now)
        same: dict[str, list[dict[str, Any]]] = {}
        for h in reversed(rows):
            same.setdefault(f"{h['kind']}:{h['key']}", []).append(h)
        out = {}
        for lang, es in (("es", True), ("en", False)):
            parts = [("Pendiente: " if es else "Pending: ") + pick(n["title"], lang) for n in waiting[:2]]
            for group in list(same.values())[:3]:
                parts.append(pick(happened(group[-1], now), lang) + ("" if len(group) == 1 else f" ({len(group)} veces)" if es else f" ({len(group)} times)"))
            if len(same) > 3:
                parts.append(f"Y {len(same) - 3} cosas más" if es else f"And {len(same) - 3} more")
            proofs = []
            if asked.get("state") == "ok" and now - asked["at"] < 7200:
                proofs.append(f"el modelo contesta en {asked['seconds'] or 0:.1f} s".replace(".", ",") if es else f"the model answers in {asked['seconds'] or 0:.1f} s")
            if good and now - good < 30 * 3600:
                proofs.append("la copia de esta noche se puede restaurar" if es else "last night's copy can be restored")
            tail = join(proofs, lang)
            out[lang] = ". ".join([*parts, tail[:1].upper() + tail[1:]] if tail else parts) + "." if parts else ("Todo bien" if es else "All well") + (f": {tail}." if tail else ".")
        return {"title": t(f"Las Sparks, {DAYS['es'][d.tm_wday]} {d.tm_mday}", f"The Sparks, {DAYS['en'][d.tm_wday]} {d.tm_mday}"), "text": out, "waiting": len(waiting), "happened": len(rows)}

    # ------------------------------------------------------------------ signs of life
    def _pulse(self, now: float, hold: float = 0.0, wait: float = 20.0) -> None:
        if not self.data["lookouts"]:
            return
        here = self.here()
        hold = hold or ((self.data.get("hold") or {}).get("until") or 0.0)
        if here is None:                                        # on the PC nobody has to watch over it from a Spark
            hold = now + 365 * 86400
        pulse = {"at": now, "hold": hold, "wanted": (self.data.get("wanted") or {}).get("recipe"), "away": self.away()}
        if here:
            try:
                PLACE_DIR.mkdir(parents=True, exist_ok=True)
                write_json_atomic(PLACE_DIR / "pulse.json", pulse)
            except OSError as exc:
                log.warning("pulse: %s", exc)
        if now - self._pulse_far >= PULSE_FAR_S or wait < 20:
            self._pulse_far = now
            for node_id in [n for n in self.data["lookouts"] if n != here]:
                try:
                    self.helper(node_id, "pulse", pulse=pulse, timeout=wait)
                except SparkError:
                    pass

    # ------------------------------------------------------------------ what is left on each Spark
    def _leave(self, node: Any, name: str, text: str) -> None:
        res = node.transport.run(f"umask 077; mkdir -p {PLACE} && cat > {PLACE}/{name}.new && mv {PLACE}/{name}.new {PLACE}/{name}", stdin=text, timeout=30)
        if res.rc:
            raise SparkError("remote_failed", f"{node.conf['name']}: {name} could not be written.", hint=res.err.strip()[-200:])

    def _cron(self, node: Any, name: str) -> None:
        res = node.transport.run(f"python3 {PLACE}/{name}.py --install", timeout=30)
        if res.rc or '"ok": true' not in res.out:
            raise SparkError("remote_failed", f"{node.conf['name']}: {name} could not be installed.", hint=(res.err or res.out)[-200:])

    def install(self, nodes: Optional[list[str]] = None, *, lookouts: bool = True) -> dict[str, Any]:
        """The brake on every Spark (unless it is switched off in the settings), one lookout beside this app and one on each of two others. Asking again only refreshes them."""
        here, failed = self.here(), {}
        chosen = [self.s.cluster.node(n) for n in nodes] if nodes else [n for n in self.nodes() if n.online]
        caps = self.opt("gpu_cap")
        for node in chosen:
            try:
                if not self.opt("brake"):
                    if node.id in self.data["brakes"]:
                        node.transport.run(f"cd {PLACE} && python3 cool.py --off; rm -f cool.json", timeout=60)
                        self.data["brakes"].remove(node.id)
                    continue
                self._leave(node, "cool.py", (FOLDER / "cool.py").read_text(encoding="utf-8"))
                self._leave(node, "cool.json", json.dumps({"ceiling_mhz": caps.get(node.id) or self.s.settings["workshop_gpu_mhz"] or None, "work": self.s.settings["workshop_dir"],
                                                               "guard": self.s.settings["remote_dir"].rstrip("/") + "/workshop/guard.json"}))
                self._cron(node, "cool")
                self.data["brakes"] = sorted({*self.data["brakes"], node.id})
            except SparkError as exc:
                failed[node.id] = exc.message
        if lookouts and here:
            me = self.s.cluster.node(here)
            others = [n for n in chosen if n.id != here and n.online][:2]
            nets = [v for v in ((me.metrics or {}).get("net") or {}).values()]
            conf = {"name": me.conf["name"], "lang": self.lang(), "unit": "prometheus.service", "url": self.url(), "since": self.clock(), "keys": self.phone.keys(),
                    "hosts": list(dict.fromkeys([me.api_host(), *[a.split("/")[0] for v in nets if v.get("fabric") for a in v.get("v4") or []]])),
                    "macs": sorted({m for m in [(self.s.power.macs.get(here) or {}).get("mac"), *[v.get("mac") for v in nets if v.get("v4")]] if m})}
            done = []
            for order, node in enumerate([me, *others]):
                try:
                    for name in ("lookout.py", "webpush.py"):
                        self._leave(node, name, (FOLDER / name).read_text(encoding="utf-8"))
                    witness = [n.api_host() for n in self.nodes() if n.id not in (here, node.id)]
                    self._leave(node, "lookout.json", json.dumps({**conf, "role": "far" if order else "near", "order": order, "witness": witness}))
                    self._cron(node, "lookout")
                    done.append(node.id)
                except SparkError as exc:
                    failed[node.id] = exc.message
            self.data["lookouts"], self._pulse_far = done, 0.0
            self._pulse(self.clock())
        self._looked.clear()
        self._save()
        return {"ok": not failed, "brakes": self.data["brakes"], "lookouts": self.data["lookouts"], **({"failed": failed} if failed else {}), **({} if here or not lookouts else {"note": "Prometheus is not on a Spark: no lookouts."})}

    def uninstall(self) -> dict[str, Any]:
        for node_id in {*self.data["lookouts"], *self.data["brakes"]}:
            self.s.cluster.node(node_id).transport.run(f"cd {PLACE} && {{ [ -f lookout.py ] && python3 lookout.py --remove; rm -f lookout.json; [ -f cool.py ] && python3 cool.py --off; rm -f cool.json; }}", timeout=60)
        self.data["lookouts"], self.data["brakes"] = [], []
        self._save()
        return {"ok": True}
