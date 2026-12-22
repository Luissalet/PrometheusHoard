"""The nightly copy: what lives on one Spark, kept on another, and brought back when it is needed.

``remote/keep.py`` does the work on both ends; this says what to copy, where, and follows it. The pieces travel through this app's own
connections (``Transport.pipe_to``), so the Sparks need no keys for each other. A copy counts as good only after its proof: every database rebuilt
on the other Spark, opened, checked and with the same rows as the original, and every new piece read back."""

from __future__ import annotations

import json
import logging
import posixpath
import time
from typing import Any, Callable, Optional

from ..errors import SparkError
from ..transport import remote_script

log = logging.getLogger("prometheus.house.copies")
PLACE = "~/.local/share/prometheus-house"
STORE = PLACE + "/copies"
#: Apps of the trip are children of one service: their data is what matters, their code is on the PC and in the repository.
TRIP_ROOT = "~/hoard-travel"


def stamp_of(t: float) -> str:
    return time.strftime("%Y%m%d-%H%M", time.localtime(t))


class Copies:
    def __init__(self, cluster: Any, *, looks: Callable[[], dict[str, dict[str, Any]]], options: Callable[[], dict[str, Any]], clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        self.cluster = cluster
        self.looks = looks                # node id -> its last look (house.py)
        self.options = options            # {"to": node or "", "keep": copies, "skip": [...]}
        self.clock = clock
        self.sleep = sleep
        self._ready: set[tuple[str, int]] = set()

    # ------------------------------------------------------------------ the helper on each end
    def keep(self, node: Any, op: str, *, timeout: float = 3600.0, **args: Any) -> dict[str, Any]:
        text = remote_script("keep")
        mark = (node.id, hash(text))
        if mark not in self._ready:
            res = node.transport.run(f"mkdir -p -m 700 {PLACE} && cat > {PLACE}/keep.py", stdin=text, timeout=30)
            if res.rc:
                raise SparkError("remote_failed", f"{node.conf['name']}: {res.err.strip()[:200]}")
            self._ready.add(mark)
        res = node.transport.run(self.command(op, **args), timeout=timeout)
        lines = [ln for ln in res.out.splitlines() if ln.strip()]
        try:
            said = json.loads(lines[-1])
        except (IndexError, ValueError) as exc:
            self._ready.discard(mark)
            raise SparkError("remote_failed", f"{node.conf['name']}: {op} said nothing (exit {res.rc}).", hint=(res.err or res.out)[-300:]) from exc
        if isinstance(said, dict) and said.get("error") and said.get("code"):
            raise SparkError("remote_failed", f"{node.conf['name']}: {said['error']}")
        return said

    @staticmethod
    def command(op: str, **args: Any) -> str:
        return f"python3 {PLACE}/keep.py {q_json({'op': op, **args})}"

    # ------------------------------------------------------------------ what and where
    def sources(self) -> list[dict[str, Any]]:
        """Every app with data on a Spark, from what the last look found there."""
        out = []
        for node_id, look in self.looks().items():
            for s in look.get("services") or []:
                if s["id"].startswith("hoard-travel") or not s.get("folder") or s.get("enabled") == "disabled":
                    continue
                out.append({"app": s["id"], "title": s.get("title") or s["id"], "node": node_id, "root": s["folder"], "parts": ["."], "data": ["data"], "unit": s["id"], "port": s.get("port"),
                            "cmd": s.get("cmd") or [], "env": s.get("env") or {}})
            trip = look.get("trip") or {}
            if trip.get("hub") == "node" and trip.get("phase") == "active":
                rows = [("hub", "Hub", [TRIP_ROOT + "/hub/data"])] + [(a["id"], a.get("name") or a["id"], a.get("data") or [f"{TRIP_ROOT}/apps/{a['id']}/data"]) for a in trip.get("apps") or []]
                for app, title, paths in rows:
                    parts = sorted({posixpath.relpath(self._inside(p), "/") for p in paths} - {"."})
                    if parts:
                        out.append({"app": "viaje-" + app, "title": title, "node": node_id, "root": TRIP_ROOT, "parts": parts, "data": parts, "unit": "hoard-travel-hub", "port": None, "cmd": [], "env": {}})
        return out

    @staticmethod
    def _inside(path: str) -> str:
        """A path of the trip as ``/apps/kafka/data``: with ``~`` or with the whole home, it is the same folder."""
        return "/" + path.split("/hoard-travel/", 1)[1].strip("/") if "/hoard-travel/" in path else "/"

    def source(self, app: str) -> dict[str, Any]:
        found = next((s for s in self.sources() if s["app"] == app), None)
        if not found:
            raise SparkError("not_found", f"{app} does not live on a Spark now.", hint="house_status lists the apps that do.")
        return found

    def keeper(self, source_node: str, used: str = "") -> Any:
        """The Spark that keeps the copies: the chosen one, else the one used last, else the one with most room. Never the one that has the data."""
        for ref in (self.options().get("to"), used):
            if ref:
                node = self.cluster.node(ref)
                if node.id != source_node and node.online:
                    return node
        others = [n for n in self.cluster.enabled() if n.id != source_node and n.online]
        if not others:
            raise SparkError("unreachable", "No other Spark answers to keep the copy.")
        return max(others, key=lambda n: max((d.get("free") or 0 for d in (n.metrics or {}).get("disks") or []), default=0))

    # ------------------------------------------------------------------ copying
    def _pass(self, src: Any, path: str, dst: Any, to: str) -> None:
        src.transport.pipe_to(f"cat {path}", dst.transport, f"cat > {to}")

    def one(self, s: dict[str, Any], keeper: Any, stamp: str, *, since: str = "", tell: Callable[[str], None] = lambda line: None) -> dict[str, Any]:
        src, app, t0 = self.cluster.node(s["node"]), s["app"], self.clock()
        stage, incoming, last = f"{PLACE}/stage-{app}", f"{PLACE}/incoming-{app}.json", f"{PLACE}/last-{app}.json"
        self.keep(keeper, "list", store=STORE)                              # leaves the helper there and proves the folder can be read
        tell(f"{s['title']}: leyendo")
        scan = self.keep(src, "scan", root=s["root"], parts=s["parts"], stage=stage, before=last, skip=self.options().get("skip") or [])
        sent = 0
        try:
            done: dict[str, Any] = {}
            for turn in range(4):
                self._pass(src, scan["list"], keeper, incoming)
                lack = self.keep(keeper, "missing", store=STORE, list=incoming, want=incoming + ".want")
                if lack["missing"]:
                    self._pass(keeper, incoming + ".want", src, f"{stage}/want.json")
                    tell(f"{s['title']}: {lack['missing']} trozos de {lack['pieces']}")
                    sent += src.transport.pipe_to(self.command("send", list=scan["list"], want=f"{stage}/want.json"), keeper.transport, self.command("receive", store=STORE))
                done = self.keep(keeper, "commit", store=STORE, list=incoming, app=app, stamp=stamp, extra={"from": src.id, "sent": sent, "title": s["title"]})
                if done["ok"]:
                    break
                self.keep(src, "again", list=scan["list"], files=done["missing"])      # files written meanwhile: listed as they are now
            if not done.get("ok"):
                raise SparkError("remote_failed", f"{s['title']}: {done.get('count')} files keep changing.", hint=", ".join((done.get("missing") or [])[:3]))
            src.transport.run(f"cp {scan['list']} {last}", timeout=60)       # tomorrow's list starts from this one: what has not changed is not read again
            tell(f"{s['title']}: comprobando que se puede restaurar")
            proof = self.keep(keeper, "prove", store=STORE, app=app, stamp=stamp, since=since, timeout=7200)
        finally:
            try:
                self.keep(src, "drop", path=stage)
            except SparkError:
                pass
        return {"app": app, "title": s["title"], "stamp": stamp, "node": src.id, "keeper": keeper.id, "files": done["files"], "bytes": done["bytes"], "sent": sent, "dbs": done["dbs"],
                "bad": scan["bad"], "hurt": done["hurt"], "proof": proof, "ok": bool(proof["ok"]), "seconds": round(self.clock() - t0, 1)}

    def run(self, *, app: str = "", used: str = "", whole: bool = False, tell: Callable[[str], None] = lambda line: None, stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
        """Every app (or one), one after another. ``whole`` reads back everything there is, not only what is new."""
        t0, rows = self.clock(), []
        todo = [self.source(app)] if app else self.sources()
        if not todo:
            return {"at": t0, "ok": True, "empty": True, "apps": []}
        keeper = None
        for s in todo:
            if stop():
                break
            try:
                keeper = self.keeper(s["node"], used)
                old = [c for c in self.keep(keeper, "list", store=STORE)["copies"] if c["app"] == s["app"] and (c.get("proof") or {}).get("ok")]
                rows.append(self.one(s, keeper, stamp_of(self.clock()), since="" if whole or not old else old[0]["stamp"], tell=tell))
            except SparkError as exc:
                log.warning("copy of %s: %s", s["app"], exc.message)
                rows.append({"app": s["app"], "title": s["title"], "ok": False, "error": exc.message + (f" ({exc.hint})" if exc.hint else ""), "node": s["node"]})
        pruned = None
        if keeper is not None and not app:
            try:
                pruned = self.keep(keeper, "prune", store=STORE, keep=self.options().get("keep") or 7)
            except SparkError as exc:
                log.warning("prune: %s", exc.message)
        return {"at": t0, "seconds": round(self.clock() - t0, 1), "ok": bool(rows) and all(r["ok"] for r in rows), "keeper": keeper.id if keeper else "", "apps": rows, "pruned": pruned}

    def listing(self, used: str = "") -> dict[str, Any]:
        for ref in dict.fromkeys(x for x in (self.options().get("to"), used) if x):
            node = self.cluster.node(ref)
            if node.online:
                return {"keeper": node.id, **self.keep(node, "list", store=STORE)}
        return {"keeper": "", "copies": [], "bytes": 0}

    # ------------------------------------------------------------------ bringing back
    def restore(self, app: str, stamp: str, *, used: str, only: Optional[list[str]] = None, healthy: Callable[[dict[str, Any]], bool] = lambda s: True,
                mend: Callable[..., Any] = lambda *a, **k: None, tell: Callable[[str], None] = lambda line: None) -> dict[str, Any]:
        """The data of an app as it was in a copy. It is rebuilt and checked beside the live one; only then is the app stopped, the folders change
        places and it starts again. If it does not answer, everything goes back to how it was."""
        s = self.source(app)
        if app == "prometheus":
            raise SparkError("invalid", "Prometheus cannot replace its own data while it runs.", hint="Stop its service on the Spark and use keep.py rebuild there.")
        home, keeper = self.cluster.node(s["node"]), self.keeper(s["node"], used)
        parts, tag = [p.strip("/") for p in (only or s["data"])], time.strftime("%Y%m%d-%H%M%S", time.localtime(self.clock()))
        base, back = f"{PLACE}/back-{app}", f"{PLACE}/back-{app}/store"
        want = {"want": f"{PLACE}/out-{app}.json", "list_to": f"{PLACE}/out-{app}-list.json"}
        tell("Trayendo la copia")
        self.keep(home, "drop", path=base)
        need = self.keep(keeper, "wants", store=STORE, app=app, stamp=stamp, only=parts, **want)
        if not need["files"]:
            raise SparkError("not_found", f"There is nothing of {', '.join(parts)} in that copy.")
        home.transport.run(f"mkdir -p {back}", timeout=20)
        try:
            self._pass(keeper, want["list_to"], home, f"{base}/list.json")
            keeper.transport.pipe_to(self.command("send", store=STORE, want=want["want"]), home.transport, self.command("receive", store=back))
            tell("Rehaciendo los ficheros")
            self.keep(home, "rebuild", store=back, list=f"{base}/list.json", dest=f"{base}/new")
            tell("Cambiando los datos de sitio")
            mend(s, "stop")
            try:
                moved = self.keep(home, "swap", root=s["root"], new=f"{base}/new", parts=parts, tag=tag, caches=True)["done"]
            except SparkError:
                mend(s, "start")
                raise
            mend(s, "start")
            tell("Comprobando que contesta")
            if not healthy(s):
                mend(s, "stop")
                self.keep(home, "unswap", root=s["root"], tag=tag, done=moved)
                mend(s, "start")
                raise SparkError("remote_failed", f"{s['title']} did not answer with that copy: it is back to how it was.", hint="Try another night.")
        finally:
            try:
                self.keep(home, "drop", path=base)
            except SparkError:
                pass
        return {"app": app, "title": s["title"], "stamp": stamp, "parts": parts, "aside": [d["aside"] for d in moved], "files": need["files"], "bytes": need["bytes"]}

    def boot(self, app: str, stamp: str, *, used: str) -> dict[str, Any]:
        """Start the app itself with what came back, on the Spark that keeps it, with no way out to anything real."""
        s = self.source(app)
        if not s["cmd"] or not s["port"]:
            return {"ok": None, "why": "command"}
        return self.keep(self.keeper(s["node"], used), "boot", store=STORE, app=app, stamp=stamp, cmd=s["cmd"], env=s["env"], was=s["root"], port=s["port"], timeout=1800)


def q_json(value: Any) -> str:
    return "'" + json.dumps(value).replace("'", "'\\''") + "'"


__all__ = ["Copies", "PLACE", "STORE", "stamp_of"]
