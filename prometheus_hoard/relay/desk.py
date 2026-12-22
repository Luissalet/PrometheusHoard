"""The relay seen from the app: what each Spark has to have, where it is up to, and its buttons. The programs work alone once they are there."""

from __future__ import annotations

import getpass
import json
import logging
import shlex
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from ..errors import SparkError
from ..hoard_link.atomic import read_json, write_json_atomic

log = logging.getLogger("prometheus.relay")
PLACE = "~/.local/share/prometheus-house/relay"
FOLDER = Path(__file__).resolve().parent
PROGRAMS = ("ground.py", "flow.py", "merge.py", "trip.py", "carry.py", "post.py")
PORT = 5297
#: What each app keeps apart: ``skip`` is made again by itself, ``kit`` is big and changes little (it goes with the programs), ``vital`` must be sound to go on.
APPS: dict[str, dict[str, Any]] = {
    "faustus": {"name": "Faustus", "vital": ["app.db"], "kit": ["fastembed_cache"], "files": [],
                "skip": ["fastembed_cache", "llm_traces", "logs", "runtime", ".cache", ".faustus-tmp", "cache", "tts_cache", "worker_caches", "reach-browser", "browser-profile", "desktop-profile", "desktop-profile-apps",
                         "mcp_logs", "launch_logs", "injection_evals", "whatsapp/bridge.json", "process_handles.json", "process_handles_mcp.json", "*.log"]},
    "hermes": {"name": "Hermes", "vital": ["native/products/data/tantalus.db", "native/shipments/data/phileas.db"], "kit": ["native/products/data/browser-profile"],
               "skip": ["logs", "cache", "legacy-material", "native/*/data/cache", "native/*/data/logs", "native/*/data/browser-profile"]},
}
#: The Hub and its apps while they are on a trip on that Spark (``docs/travel.md`` of the Hub). ``!``: only that is data, the rest of the folder are programs.
TRIP = {"id": "trip", "name": "el Hub", "name_en": "the Hub", "root": "~", "data": "hoard-travel", "port": 8810, "health": "/api/health", "vital": ["state.json"], "kit": [],
        "skip": ["!state.json", "!hub/data", "!hub/extra", "!apps/*/data", "!apps/*/extra"]}
EXTRAS = ["node", "hub-link.json", "hub-token", "agora-person-mcp-token", "mail_helper.py", "placement_process.py"]
GUARD = """# written by Prometheus's Hoard: before starting, ask whether another Spark is in charge (docs/RELAY.md)
[Service]
ExecCondition=/bin/sh -c '[ ! -f {place}/post.py ] || exec /usr/bin/python3 {place}/post.py may-start %N'
TimeoutStartSec=150
"""
CIPHERS = "aes128-gcm@openssh.com,aes256-gcm@openssh.com,chacha20-poly1305@openssh.com"


def ask(host: str, port: int, timeout: float = 3.0) -> Optional[dict[str, Any]]:
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://{host if ':' in host else f'{host}:{port}'}/", timeout=timeout) as r:
            return json.loads(r.read(200_000))
    except (OSError, ValueError):
        return None


class Relay:
    def __init__(self, services: Any, path: Path, *, clock: Callable[[], float] = time.time, ask: Callable[..., Optional[dict[str, Any]]] = ask, demo: Any = None):
        self.s, self.path, self.clock, self.ask, self.demo = services, Path(path), clock, demo.relay_view if demo else ask, demo
        self.data: dict[str, Any] = {"nodes": {}, "home": "", "at": None, **(read_json(self.path, default={}) or {})}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ what it would be
    def plan(self) -> dict[str, Any]:
        """Who is home, who can go on and with what, from what the house already sees."""
        house = self.s.house
        looks = house.looks
        home = next((n for n, look in looks.items() if any(s["id"] == "faustus" and s.get("enabled") != "disabled" for s in look.get("services") or [])), "")
        if not home:
            raise SparkError("not_found", "Faustus does not live on a Spark now: there is nothing to relay.")
        apps = [self._app(s) for s in looks[home].get("services") or [] if s["id"] in APPS and s.get("cmd") and s.get("folder")]
        others = sorted((n for n in self.s.cluster.enabled() if n.id != home and n.online), key=lambda n: -max((d.get("free") or 0 for d in (n.metrics or {}).get("disks") or []), default=0))
        if not others:
            raise SparkError("unreachable", "No other Spark answers.")
        return {"home": home, "stands": [n.id for n in others[:2]], "witnesses": [n.id for n in others[2:]], "apps": apps}

    @staticmethod
    def _app(s: dict[str, Any]) -> dict[str, Any]:
        more = APPS[s["id"]]
        return {"id": s["id"], "name": more["name"], "root": s["folder"], "cwd": s["folder"], "data": "data", "unit": s["id"], "port": s.get("port") or {"faustus": 7000, "hermes": 5221}[s["id"]],
                "health": "/api/health", "cmd": s["cmd"], "env": {"PYTHONUNBUFFERED": "1", **(s.get("env") or {})}, **{k: more[k] for k in ("skip", "kit", "vital")}}

    def _hosts(self, node: Any) -> list[str]:
        nets = [v for v in ((node.metrics or {}).get("net") or {}).values() if v.get("fabric")]
        return list(dict.fromkeys([*[a.split("/")[0] for v in nets for a in v.get("v4") or [] if not a.startswith("192.168.")], node.api_host()]))

    def settings(self, plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """``relay.json`` for every Spark."""
        node = self.s.cluster.node
        name = {i: node(i).conf["name"] for i in (plan["home"], *plan["stands"], *plan["witnesses"])}
        rows = {}
        for i in name:
            hosts, role = self._hosts(node(i)), "home" if i == plan["home"] else "stand" if i in plan["stands"] else "witness"
            rows[name[i]] = {"role": role, "hosts": hosts, "user": node(i).transport.target().get("user") or getpass.getuser(), **({"order": plan["stands"].index(i) + 1} if role == "stand" else {})}
        stack = plan["apps"][0]["root"].rsplit("/", 1)[0]
        key = "~/.ssh/id_ed25519_dsv41_fabric"
        common = {"home": name[plan["home"]], "nodes": rows, "port": PORT, "off_s": 600, "lease_s": 480, "back_s": 900, "quiet_s": 300, "apps": plan["apps"], "trip": TRIP, "stack": stack,
                  "extras": [f"{stack}/{x}" for x in EXTRAS] + ["~/.cache/ms-playwright"],
                  "ssh": ["ssh", "-i", key, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3",
                          "-o", "StrictHostKeyChecking=accept-new", "-c", CIPHERS],
                  "house_port": 5205, "lang": self.s.house.lang(), "url": self.s.house.url().rsplit(":", 1)[0] if self.s.house.url().count(":") > 1 else self.s.house.url(), "phone": self.s.house.phone.keys(),
                  **({"address": self.data["address"]} if self.data.get("address") is not None else {})}
        return {i: {**common, "me": name[i]} for i in name}

    # ------------------------------------------------------------------ putting it in place
    def _put(self, node: Any, name: str, text: str, mode: str = "600") -> None:
        res = node.transport.run(f"mkdir -p -m 700 {PLACE} && umask 077 && cat > {PLACE}/{name}.new && chmod {mode} {PLACE}/{name}.new && mv {PLACE}/{name}.new {PLACE}/{name}", stdin=text, timeout=30)
        if res.rc:
            raise SparkError("remote_failed", f"{node.conf['name']}: {name} could not be left there.", hint=res.err[-200:])

    def _run(self, node: Any, command: str, timeout: float = 60.0) -> dict[str, Any]:
        if self.demo:
            return self.demo.relay_do(node, command)
        res = node.transport.run(f"python3 {PLACE}/post.py {command}", timeout=timeout)
        try:
            return json.loads(res.out.strip().splitlines()[-1])
        except (IndexError, ValueError) as exc:
            raise SparkError("remote_failed", f"{node.conf['name']}: {command.split()[0]} said nothing.", hint=(res.err or res.out)[-300:]) from exc

    def install(self) -> dict[str, Any]:
        """The programs on every Spark, the others first: when home starts asking, somebody answers. Asking again refreshes them; the apps do not stop."""
        if self.demo:
            self.data.update(home="spark3", at=self.clock(), nodes={n.id: {"name": n.conf["name"], "hosts": [n.id], "role": "home" if n.id == "spark3" else "stand"} for n in self.s.cluster.enabled()})
            return {"ok": True, "home": "spark3", "stands": [i for i in self.data["nodes"] if i != "spark3"], "witnesses": []}
        with self._lock:
            plan = self.plan()
            conf = self.settings(plan)
            for i in [*plan["stands"], *plan["witnesses"], plan["home"]]:
                node = self.s.cluster.node(i)
                for p in PROGRAMS:
                    self._put(node, p, (FOLDER / p).read_text(encoding="utf-8"))
                self._put(node, "keep.py", (FOLDER.parent / "remote" / "keep.py").read_text(encoding="utf-8"))
                self._put(node, "../webpush.py", (FOLDER.parent / "house" / "webpush.py").read_text(encoding="utf-8"))
                self._put(node, "relay.json", json.dumps(conf[i], ensure_ascii=False, indent=1))
                if i in plan["stands"]:
                    self._put(node, "../relevo", f"#!/bin/sh\n# lookout.py calls this when the Spark of the services does not answer\nexec /usr/bin/python3 {PLACE.replace('~', '$HOME')}/post.py lookout \"$@\"\n", "700")
                if i == plan["home"]:
                    self._guard(node, [a["unit"] for a in plan["apps"]])
                self._run(node, "restart")
            self.data.update(home=plan["home"], nodes={i: {"name": c["me"], "hosts": c["nodes"][c["me"]]["hosts"], "role": c["nodes"][c["me"]]["role"]} for i, c in conf.items()}, at=self.clock())
            write_json_atomic(self.path, self.data)
        return {"ok": True, "home": plan["home"], "stands": plan["stands"], "witnesses": plan["witnesses"]}

    def _guard(self, node: Any, units: list[str]) -> None:
        for u in units:
            folder = f"~/.config/systemd/user/{shlex.quote(u)}.service.d"
            res = node.transport.run(f"mkdir -p {folder} && cat > {folder}/relay.conf", stdin=GUARD.format(place=PLACE.replace("~", "%h")), timeout=20)
            if res.rc:
                raise SparkError("remote_failed", f"{node.conf['name']}: {u} could not be guarded.", hint=res.err[-200:])
        node.transport.run("systemctl --user daemon-reload", timeout=30)

    def uninstall(self, *, forget: bool = False) -> dict[str, Any]:
        """Out of every Spark, home first so nothing keeps it from starting. The copies stay unless ``forget``."""
        if self.demo:
            self.data.update(nodes={}, home="", at=None)
            return {"ok": True}
        with self._lock:
            now = self.status()
            if now.get("holder") and now["holder"] not in ("-", now.get("home_name")):
                raise SparkError("busy", f"{now['holder']} is in charge now: its work has to go back home first.", hint="relay_back")
            failed = {}
            for i in sorted(self.data["nodes"], key=lambda x: x != self.data["home"]):
                try:
                    node = self.s.cluster.node(i)
                    if i == self.data["home"]:
                        node.transport.run("rm -f " + " ".join(f"~/.config/systemd/user/{u}.service.d/relay.conf" for u in APPS) + "; systemctl --user daemon-reload", timeout=30)
                    node.transport.run(f"cd {PLACE} 2>/dev/null && python3 post.py remove; rm -f {PLACE}/../relevo; cd {PLACE} 2>/dev/null && rm -f post.py relay.json term.json armed.json cleared.json alive.json ack.json flow.json"
                                       + (f"; rm -rf {PLACE}" if forget else ""), timeout=120)
                except SparkError as exc:
                    failed[i] = exc.message
            self.data.update(nodes={k: v for k, v in self.data["nodes"].items() if k in failed}, at=None)
            write_json_atomic(self.path, self.data)
        return {"ok": not failed, **({"failed": failed} if failed else {})}

    # ------------------------------------------------------------------ how it is
    def views(self) -> dict[str, Optional[dict[str, Any]]]:
        out: dict[str, Optional[dict[str, Any]]] = {i: None for i in self.data["nodes"]}

        def look(i: str) -> None:
            for h in self.data["nodes"][i]["hosts"]:
                out[i] = out[i] or self.ask(h, PORT)
        threads = [threading.Thread(target=look, args=(i,), daemon=True) for i in out]
        for th in threads:
            th.start()
        for th in threads:
            th.join(10)
        return out

    def status(self) -> dict[str, Any]:
        if not self.data["nodes"]:
            return {"installed": False, "sentence": {"es": "Sin preparar: si se apaga la Spark de Faustus, no sigue nadie.", "en": "Not set up: if the Spark of Faustus goes off, nobody goes on."}}
        views, now, names = self.views(), self.clock(), {i: d["name"] for i, d in self.data["nodes"].items()}
        said = [v for v in views.values() if v]
        term = max((v["term"] for v in said), key=lambda t: t["n"], default=None)
        rows = []
        for i, v in views.items():
            copy = (v or {}).get("copy") or {}
            rows.append({"id": i, "name": names[i], "role": self.data["nodes"][i]["role"], "on": bool(v), "term": (v or {}).get("term", {}).get("n"), "phase": (v or {}).get("phase") or "", "why": (v or {}).get("why") or "",
                         **({"behind_s": round(max(0.0, v["at"] - copy["until"])), "tried": copy.get("tried"), "tried_ok": copy.get("tried_ok")} if v and copy.get("until") else {}),
                         **({"address": v["address"]} if (v or {}).get("address") else {}),
                         **({"flows": v["flows"]} if (v or {}).get("flows") else {})})
        home = names.get(self.data["home"], "")
        who = next((v["who"] for v in said if term and v["me"] == term["holder"] and v.get("who")), ["Faustus y Hermes", "Faustus and Hermes"])
        out = {"installed": True, "who": {"es": who[0], "en": who[1]}, "home": self.data["home"], "home_name": home, "holder": term["holder"] if term else None, "term": term, "sparks": rows, "now": now}
        out["sentence"] = self.sentence(out)
        return out

    @staticmethod
    def sentence(s: dict[str, Any]) -> dict[str, str]:
        t, home, who = s["term"], s["home_name"], s.get("who") or {"es": "Faustus y Hermes", "en": "Faustus and Hermes"}
        if not t:
            return {"es": "Ninguna Spark contesta al relevo.", "en": "No Spark answers the relay."}
        when = time.strftime("%H:%M", time.localtime(t["since"]))
        if t["holder"] == "-":
            return {"es": f"Faustus y Hermes no están en la {home}: el relevo descansa.", "en": f"Faustus and Hermes are not on {home}: the relay rests."}
        if t["holder"] != home:
            if t.get("failed"):
                return {"es": f"La {t['holder']} intentó seguir y no pudo.", "en": f"{t['holder']} tried to go on and could not."}
            es = f"{who['es']} están en la {t['holder']} desde las {when}."
            en = f"{who['en']} are on {t['holder']} since {when}."
            back = next((r for r in s["sparks"] if r["id"] == s["home"] and r["on"]), None)
            if back and t.get("why") == "moved":
                return {"es": es + " Vuelven cuando lo digas.", "en": en + " They come back when you say so."}
            return {"es": es + (f" La {home} ya contesta y los traerá cuando no los uses." if back else f" La {home} no contesta."), "en": en + (f" {home} answers and will bring them back when they are quiet." if back else f" {home} does not answer.")}
        ready = sorted((r for r in s["sparks"] if r["role"] == "stand" and "behind_s" in r), key=lambda r: r["behind_s"])
        if not ready:
            return {"es": f"Aún no hay copia en otra Spark: si se apaga la {home}, no sigue nadie.", "en": f"There is no copy on another Spark yet: if {home} goes off, nobody goes on."}
        best = ready[0]
        ago = f"{best['behind_s']} s" if best["behind_s"] < 120 else f"{round(best['behind_s'] / 60)} min"
        return {"es": f"Si se apaga la {home}, {who['es']} siguen en la {best['name']} a los 10 minutos, con todo hasta {ago} antes.",
                "en": f"If {home} goes off, {who['en']} go on in {best['name']} after 10 minutes, with everything up to {ago} before."}

    # ------------------------------------------------------------------ buttons
    def _home(self) -> Any:
        if not self.data["home"]:
            raise SparkError("not_found", "The relay is not set up.", hint="relay_install")
        return self.s.cluster.node(self.data["home"])

    def move(self, to: str = "") -> dict[str, Any]:
        name = self.s.cluster.node(to).conf["name"] if to else ""
        return self._checked(self._run(self._home(), f"move {shlex.quote(name)}".strip()))

    def back(self) -> dict[str, Any]:
        return self._checked(self._run(self._home(), "back"))

    def address(self) -> dict[str, Any]:
        """The Sparks in line get an address of their own; the person opens each link once and that is all."""
        if not self.data["nodes"]:
            raise SparkError("not_found", "The relay is not set up.", hint="relay_install")
        if self.data.get("address") is None:
            self.data["address"] = {}
            self.install()
        rows = []
        for i, d in self.data["nodes"].items():
            if d["role"] == "stand":
                said = self._run(self.s.cluster.node(i), "address", timeout=300)
                rows.append({"spark": i, "name": d["name"], **{k: said.get(k) for k in ("open", "url", "error") if said.get(k)}})
        return {"ok": all(not r.get("error") for r in rows), "sparks": rows}

    def rehearse(self, node: str = "") -> dict[str, Any]:
        chosen = node or next((i for i, d in self.data["nodes"].items() if d["role"] == "stand"), "")
        if not chosen:
            raise SparkError("not_found", "The relay is not set up.", hint="relay_install")
        return {"spark": chosen, **self._run(self.s.cluster.node(chosen), "rehearse", timeout=900)}

    @staticmethod
    def _checked(said: dict[str, Any]) -> dict[str, Any]:
        if not said.get("ok"):
            raise SparkError("busy", str(said.get("error") or "It cannot be done now."))
        return said


__all__ = ["Relay"]
