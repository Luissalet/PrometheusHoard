"""What each Spark says when it is asked, and what is made of it: services, disks, memory, the way out, what expires, machines that go off and heat."""

from __future__ import annotations

import logging
from typing import Any, Optional

from ..errors import SparkError
from .words import gb, hour, join, t

log = logging.getLogger("prometheus.house")

LOOK_S, LOOK_FAR_S = 60.0, 300.0    # a Spark where the family lives; any other
NET_S, DEEP_S = 300.0, 600.0
OFF_S = 180.0                       # a Spark is off after this long without an answer
STARTING_S = 240.0                  # a service that has just started is not late yet
STOPPED_S = 1200.0                  # somebody may have stopped it on purpose
HEAT_WAITS = (0.0, 1800.0, 3600.0)
HOT_BOARD_C = 99.0                  # the brake should never let it get here
LOW_FREE, LOW_BYTES, FULL_FREE, FULL_BYTES = 0.10, 60e9, 0.05, 20e9
KEY_DAYS, PHONE_DAYS, CERT_DAYS = 30.0, 14.0, 7.0
ADMIN = "https://login.tailscale.com/admin/machines"


def short(title: str) -> str:
    """«Hermes's Hoard» is Hermes."""
    return title.split("'s ")[0].replace(" Hoard", "").strip() or title


class Checks:
    # ------------------------------------------------------------------ looking
    def _lives(self, node_id: str) -> bool:
        return bool((self.looks.get(node_id) or {}).get("services")) or self.here() == node_id

    def _look(self, now: float) -> None:
        due = [n for n in self.nodes() if n.online and now - self._looked.get(n.id, 0) >= (LOOK_S if self._lives(n.id) else LOOK_FAR_S)]

        def one(node: Any) -> None:
            home = self._lives(node.id) or node.id not in self.looks
            net, deep = home and now - self._net_at.get(node.id, 0) >= NET_S, home and now - self._deep_at.get(node.id, 0) >= DEEP_S
            known, old = self.data["known"].setdefault(node.id, {}), self.looks.get(node.id) or {}
            try:
                got = self.helper(node.id, "look", timeout=150, known={k: {"port": v.get("port")} for k, v in known.items()}, boot=self.data["boots"].get(node.id) or "", net=net, deep=deep,
                                  remote_dir=self.s.settings["remote_dir"])
            except SparkError as exc:
                log.debug("house: %s: %s", node.id, exc.message)
                self._looked[node.id] = now - LOOK_S / 2
                return
            if net:
                self._net_at[node.id] = now
            if deep:
                self._deep_at[node.id] = now
            got["net_at"] = now if net else old.get("net_at")
            got["net"], got["door"] = (got.get("net"), got.get("door")) if net else (old.get("net"), old.get("door"))
            before = {s["id"]: s for s in old.get("services") or []}
            for s in got.get("services") or []:
                was = before.get(s["id"]) or {}
                if not deep and s.get("pid") == was.get("pid"):      # what the deep look said stays until the next one
                    s.update({k: was[k] for k in ("page", "ready") if was.get(k)})
                s["port"] = s.get("port") or (known.get(s["id"]) or {}).get("port")
                said = s.get("health") or {}
                if said.get("code") == 200 and said.get("json", True):       # only a port that said it is the app is worth remembering
                    known.setdefault(s["id"], {})["port"] = s["port"]
            got["at"], got["fresh"] = now, True
            self.looks[node.id] = got
            self._looked[node.id] = now

        if due:
            list(self._pool.map(one, due))
        for node in due:
            self._booted(node.id, now)

    def _booted(self, node_id: str, now: float) -> None:
        """A new boot nobody ordered. Two machines within the same quarter of an hour is the power; one, that machine."""
        look = self.looks.get(node_id)
        if not look or not look.get("fresh") or not look.get("boot"):
            return
        old, self.data["boots"][node_id] = self.data["boots"].get(node_id), look["boot"]
        if not old or old == look["boot"]:
            return
        end, up = look.get("last_end") or {}, look["clock"]["now"] - look["up_s"]
        went = min(end.get("at") or up, up)
        asked = any(e["type"] in ("power.restart", "power.shutdown", "power.sleep") and e.get("node") == node_id for e in self.s.recent_events(now - 1800))
        if asked or end.get("ordered"):
            self.write("reboot", node_id, self.name(node_id), went, ended=now, minor=True)
            return
        cut = next((h for h in self.data["log"] if h["kind"] == "cut" and not h.get("ended")), None)
        lone = next((h for h in self.data["log"] if h["kind"] == "spark" and h["key"] != f"spark:{node_id}" and h.get("sudden") and abs(h["t"] - went) < 900), None)
        mine = next((h for h in self.data["log"] if h["kind"] == "spark" and h["key"] == f"spark:{node_id}" and now - (h.get("ended") or now) < 900), None)
        if cut:
            cut["nodes"] = sorted({*cut["nodes"], node_id})
        elif lone:
            lone.update(kind="cut", nodes=sorted({lone["key"].split(":")[1], node_id}), t=min(lone["t"], went), key="cut", name="", ended=None if self.data.get("wanted") else now)
        elif mine:
            mine.update(sudden=True, t=min(mine["t"], went))
        else:
            self.write("spark", f"spark:{node_id}", self.name(node_id), went, ended=now, sudden=True)
        if (cut or lone) and mine and mine is not lone:
            mine["quiet"] = True
        self._ask_at = 0.0

    # ------------------------------------------------------------------ Sparks that go off
    def _sparks(self, now: float) -> None:
        off = [n for n in self.nodes() if not n.online and n.error_since and now - n.error_since >= OFF_S and n.power_state not in ("shutting_down", "off", "sleeping")]
        for node in self.nodes():
            gone = node in off
            if node.online or gone:
                self.observe(f"spark:{node.id}", gone, now, kind="spark", name=node.conf["name"], detail=node.error or "", confirm=1, good=1,
                             repair=lambda n=node: self.s.power.act(n.id, "wake"), waits=(0.0, 240.0, 600.0), settle_s=300.0, tell=lambda tr: self._spark_words(off, now))

    def _spark_words(self, off: list[Any], now: float) -> dict[str, Any]:
        es, en = join([n.conf["name"] for n in off], "es"), join([n.conf["name"] for n in off], "en")
        since, many, want = hour(min(n.error_since or now for n in off), now), len(off) > 1, self.data.get("wanted")
        without = want and set(self._recipe_nodes(want["recipe"])) & {n.id for n in off}
        return {"title": t(f"Las {es} no responden" if many else f"La {es} no responde", f"{en} {'do' if many else 'does'} not answer"),
                "body": t(f"Desde {since['es'].replace('a las', 'las', 1)}. No se {'encienden' if many else 'enciende'} por la red: hay que pulsar su botón." + (" Hasta entonces no hay modelo." if without else ""),
                          f"Since {since['en'].replace('at ', '', 1)}. {'They do' if many else 'It does'} not wake over the network: somebody has to press the button." + (" Until then there is no model." if without else "")),
                "actions": [{"id": "wake", "label": t("Encender otra vez", "Try to wake it"), "do": "wake", "args": {"nodes": [n.id for n in off]}}]}

    # ------------------------------------------------------------------ what each look says
    def _judge(self, now: float) -> None:
        for node_id, look in list(self.looks.items()):
            if not look.get("fresh"):
                continue
            look["fresh"] = False
            trip = look.get("trip") or {}
            if trip.get("phase") != "returning":                 # everything there is on the move
                self._services(node_id, look, now)
                self._trip_apps(node_id, trip, now)
            self._disk(node_id, look, now)
            self._memory(node_id, look, now)
            self._brake(node_id, look, now)
            if look.get("net_at") == look.get("at"):
                self._way_out(node_id, look, now)

    def _services(self, node_id: str, look: dict[str, Any], now: float) -> None:
        trip = look.get("trip") or {}
        for s in look.get("services") or []:
            key, name = f"app:{node_id}/{s['id']}", short(s.get("title") or s["id"])
            if s["id"].startswith("hoard-travel"):
                name = "Hub" if s["id"].endswith("hub") else name
                if trip.get("hub") != "node" or trip.get("phase") != "active":
                    self.forget(key)
                    continue
            if s.get("enabled") == "disabled" or (s["id"] == "prometheus" and self.here() == node_id):      # moved away, or this very app
                self.forget(key)
                continue
            seen = self.data["known"].setdefault(node_id, {}).setdefault(s["id"], {})
            falls = [x for x in seen.get("falls", []) if now - x < 900]
            if s["restarts"] > seen.get("restarts", s["restarts"]):
                falls += [now] * (s["restarts"] - seen["restarts"])
            seen.update(restarts=s["restarts"], falls=falls[-20:])
            health, why, loop = s.get("health") or {}, s.get("why") or {}, len(falls) >= 4
            how, bad = "fell", True
            if s["state"] == "active" and s["sub"] != "auto-restart":
                young = look["clock"]["now"] - (s.get("since") or 0) < STARTING_S
                fine = health.get("code") == 200 and all((s.get(k) or {}).get("code", 200) not in (0, *range(500, 600)) for k in ("page", "ready"))
                how = "" if fine else "hung"
                bad = (None if loop and young else False) if fine else (None if young and not loop else True)      # up for a moment between two falls proves nothing
            elif s["state"] in ("activating", "deactivating", "reloading") and not loop and s["sub"] != "auto-restart":
                bad = None
            ordered = how == "fell" and not loop and s["state"] == "inactive" and s.get("result") == "success"
            systemd_on_it = how == "fell" and not loop and s["sub"] == "auto-restart"
            damaged = why.get("cause") == "damaged"
            self.observe(key, bad, now, kind="app", name=name, detail=why.get("last") or health.get("error") or (f"HTTP {health['code']}" if health.get("code") else ""), how="loop" if loop else how,
                         cause=why.get("cause") or "", confirm=3 if how == "hung" else 1, after_s=STOPPED_S if ordered else 120.0 if systemd_on_it else 0.0, waits=() if damaged else (0.0, 300.0, 900.0),
                         repair=lambda s=s, loop=loop, cause=why.get("cause"): self._mend_app(node_id, s, loop, cause), tell=lambda tr, s=s, name=name: self._app_words(node_id, s, name, tr))

    def _mend_app(self, node_id: str, s: dict[str, Any], loop: bool, cause: Optional[str]) -> dict[str, Any]:
        if cause == "memory":
            self.helper(node_id, "mend", what="memory", timeout=90)
        if cause == "disk":
            self.make_room(node_id)
        if loop:                                                 # it falls again and again: let it rest before the next start
            self.helper(node_id, "mend", what="stop", unit=s["id"], timeout=120)
            self.sleep(45)
        return self.helper(node_id, "mend", what="restart", unit=s["id"], timeout=130)

    def _app_words(self, node_id: str, s: dict[str, Any], name: str, tr: dict[str, Any]) -> dict[str, Any]:
        why = {"memory": t("se queda sin memoria", "it runs out of memory"), "disk": t("no queda disco", "the disk is full"), "damaged": t("una base de datos está dañada", "a database is damaged"),
               "port": t("otro programa ocupa su puerto", "another program holds its port"), "missing": t("le falta un componente", "a component is missing")}.get(tr.get("cause") or "")
        copy, said, tries = self.last_good(s["id"]), (tr.get("detail") or "")[:120], tr.get("tries") or 0
        actions = [{"id": "restart", "label": t("Reiniciar", "Restart"), "do": "restart", "args": {"node": node_id, "unit": s["id"]}}]
        if copy:
            day = hour(copy["made"], self.clock())
            actions.append({"id": "restore", "label": t("Volver a la copia", "Go back to the copy"), "do": "restore", "args": {"app": s["id"], "stamp": copy["stamp"]},
                            "ask": t(f"{name} vuelve a como estaba {day['es']}. Lo de después se guarda aparte.", f"{name} goes back to how it was {day['en']}. What came later is set aside.")})
            if tr.get("cause") == "damaged":
                actions.reverse()
        return {"title": t(f"{name} no funciona", f"{name} does not work"),
                "body": t((f"Reiniciado {tries} veces sin éxito" if tries else "No se arregla reiniciando") + (f": {why['es']}." if why else f": {said}" if said else "."),
                          (f"Restarted {tries} times without luck" if tries else "Restarting does not help") + (f": {why['en']}." if why else f": {said}" if said else ".")), "actions": actions}

    def _trip_apps(self, node_id: str, trip: dict[str, Any], now: float) -> None:
        for a in trip.get("apps") or []:                        # the Hub brings them up; here only what it does not manage in half an hour
            fine, name = a.get("asleep") or a.get("state") in ("running", "healthy"), short(a["name"])
            self.observe(f"app:{node_id}/viaje-{a['id']}", None if not a.get("state") else not fine, now, kind="app", name=name, confirm=3, how="fell", tell_after_s=1800.0,
                         tell=lambda tr, name=name: {"title": t(f"{name} no arranca", f"{name} does not start"), "body": t("El Hub lo ha intentado durante media hora.", "The Hub has tried for half an hour."),
                                                     "actions": [{"id": "restart", "label": t("Reiniciar el Hub", "Restart the Hub"), "do": "restart", "args": {"node": node_id, "unit": "hoard-travel-hub"}}]})

    # ------------------------------------------------------------------ disk and memory
    def _disk(self, node_id: str, look: dict[str, Any], now: float) -> None:
        name = self.name(node_id)
        for d in look.get("disks") or []:
            if not d["total"]:
                continue
            key = f"disk:{node_id}" + ("" if d["path"] == "/" else ":" + d["path"])
            past = self.data["disk"].setdefault(key, [])
            if not past or now - past[-1][0] >= 3600:
                past.append([round(now), d["free"]])
                del past[:-24 * 14]
            left = self.days_left(past)
            low = d["free"] < d["total"] * LOW_FREE or d["free"] < LOW_BYTES or (left is not None and left < 7 and d["free"] < d["total"] * 0.25) or d["files_free"] < 0.03 * d["files"]
            full = d["free"] < d["total"] * FULL_FREE or d["free"] < FULL_BYTES or (left is not None and left < 5)
            self.observe(key, low, now, kind="disk", name=name, detail=gb(d["free"]), free=d["free"], days=left, confirm=2, waits=(0.0, 86400.0), settle_s=600.0,
                         repair=lambda key=key: self.make_room(node_id, key), tell=lambda tr, d=d, full=full: self._disk_words(node_id, name, d, tr) if full else None)
            self.observe(f"locked:{node_id}:{d['path']}", d["read_only"], now, kind="disk", name=name, confirm=2,
                         tell=lambda tr: {"title": t(f"El disco de la {name} no deja escribir", f"The disk of {name} refuses to write"),
                                          "body": t("Suele pasar tras un fallo del disco. Al reiniciar se comprueba y casi siempre se arregla.", "It usually follows a disk error. A restart checks it and nearly always fixes it."),
                                          "actions": [{"id": "reboot", "label": t("Reiniciar la Spark", "Restart the Spark"), "do": "reboot", "args": {"node": node_id}}]})

    @staticmethod
    def days_left(past: list[list[float]]) -> Optional[float]:
        """Days until it is full at the pace of the last three days; None when it is not filling."""
        recent = [p for p in past if p[0] >= past[-1][0] - 3 * 86400]
        if len(recent) < 12:
            return None
        mx, my = sum(p[0] for p in recent) / len(recent), sum(p[1] for p in recent) / len(recent)
        slope = sum((p[0] - mx) * (p[1] - my) for p in recent) / max(1.0, sum((p[0] - mx) ** 2 for p in recent)) * 86400
        return round(recent[-1][1] / -slope, 1) if slope < -1e9 else None

    def make_room(self, node_id: str, key: str = "") -> dict[str, Any]:
        res = self.helper(node_id, "clean", do=True, remote_dir=self.s.settings["remote_dir"], timeout=1300)
        tr = self.data["troubles"].get(key)
        if tr:
            tr["freed"] = tr.get("freed", 0) + res["bytes"]
        return {"ok": True, "freed": res["bytes"], "rows": res["rows"]}

    def growth(self, node_id: str) -> Optional[dict[str, Any]]:
        """The folder that has grown most between the last two nights."""
        nights = self.data["sizes"].get(node_id) or []
        if len(nights) < 2:
            return None
        a, b = nights[-2]["rows"], nights[-1]["rows"]
        path = max(b, key=lambda p: b[p] - a.get(p, 0), default=None)
        return {"path": path, "bytes": b[path], "grew": b[path] - a.get(path, 0)} if path and b[path] - a.get(path, 0) > 1e9 else None

    def _disk_words(self, node_id: str, name: str, d: dict[str, Any], tr: dict[str, Any]) -> dict[str, Any]:
        g, days = self.growth(node_id), tr.get("days")
        return {"title": t(f"A la {name} le quedan {gb(d['free'])} de disco", f"{name} has {gb(d['free'])} of disk left"),
                "body": t((f"Lo que más ha crecido desde ayer es {g['path']}, {gb(g['grew'])}." if g else "Ya se ha borrado lo que se rehace solo.") + (f" A este paso se llena en {days:.0f} días." if days else ""),
                          (f"What has grown most since yesterday is {g['path']}, {gb(g['grew'])}." if g else "What comes back by itself is already deleted.") + (f" At this pace it is full in {days:.0f} days." if days else "")),
                "actions": [{"id": "clean", "label": t("Hacer sitio otra vez", "Make room again"), "do": "clean", "args": {"node": node_id}}]}

    def _memory(self, node_id: str, look: dict[str, Any], now: float) -> None:
        m, name = look.get("memory") or {}, self.name(node_id)
        if not m.get("total") or not look.get("services"):
            return
        tight = m["available"] < 1.2e9 or (m["available"] < 3e9 and m["swap_total"] and m["swap_free"] < 0.1 * m["swap_total"])
        fat = max((s for s in look["services"] if s.get("memory")), key=lambda s: s["memory"], default=None)
        who = short(fat["title"]) if fat else ""
        self.observe(f"memory:{node_id}", bool(tight), now, kind="memory", name=name, detail=gb(m["available"]), confirm=3, waits=(0.0, 600.0, 1800.0), settle_s=1200.0,
                     repair=lambda: self.helper(node_id, "mend", what="memory", timeout=120),
                     tell=lambda tr: {"title": t(f"La {name} va muy justa de memoria", f"{name} is very short of memory"),
                                      "body": t(f"Quedan {gb(m['available'])}. Si se acaba, el sistema cerrará algo por su cuenta." + (f" {who} es lo que más ocupa." if who else ""),
                                                f"{gb(m['available'])} left. If it runs out the system closes something on its own." + (f" {who} takes the most." if who else "")),
                                      "actions": [{"id": "restart", "label": t(f"Reiniciar {who}", f"Restart {who}"), "do": "restart", "args": {"node": node_id, "unit": fat["id"]}}] if fat else []})

    # ------------------------------------------------------------------ internet, the private address and what expires
    def _way_out(self, node_id: str, look: dict[str, Any], now: float) -> None:
        net, door, name = look.get("net") or {}, look.get("door"), self.name(node_id)
        self.observe("net", not net.get("internet"), now, kind="net", confirm=1, good=1)      # nobody can be told while it lasts, and nothing here can fix it
        if door is None or not net.get("internet"):
            return
        admin = [{"id": "admin", "label": t("Abrir Tailscale", "Open Tailscale"), "url": ADMIN}]
        ports = {d["port"]: d for d in door.get("doors") or []}
        shut = [d for d in ports.values() if d.get("cert_days") is None and d.get("error")]
        closed = door.get("state") != "Running" or not door.get("online") or bool(shut)
        self.observe(f"door:{node_id}", closed, now, kind="door", name=name, detail=str(door.get("error") or (shut[0]["error"] if shut else "") or (door.get("health") or [""])[0]), confirm=2, good=1,
                     waits=(0.0, 900.0, 3600.0), repair=lambda: self.helper(node_id, "mend", what="door", timeout=90),
                     tell=lambda tr: {"title": t("Desde fuera no se abre nada", "Nothing opens from outside"), "actions": admin,
                                      "body": t(f"La dirección privada de la {name} no funciona y reiniciarla no basta. Lo demás sigue en marcha.", f"The private address of {name} does not work and restarting it is not enough. The rest goes on.")})
        if closed:
            return
        living = {s["port"] for s in look.get("services") or [] if s.get("port") and s.get("enabled") != "disabled"}
        for old in self.data["doors"]:                          # a door that was there and is not, with its app still living here
            target = str(old["to"]).rstrip("/").rsplit(":", 1)[-1]
            if old["node"] == node_id and old["port"] not in ports and target.isdigit() and int(target) in living and not self.held(now):
                if self.helper(node_id, "mend", what="publish", port=old["port"], to=old["to"], timeout=60)["ok"]:
                    self.write("door", f"door:{node_id}", name, now, ended=now, port=old["port"])
                ports[old["port"]] = {"port": old["port"], "to": old["to"], "host": old["host"]}
        self.data["doors"] = [o for o in self.data["doors"] if o["node"] != node_id] + [{"node": node_id, "port": p, "to": d["to"], "host": d["host"]} for p, d in ports.items()]
        days = min((d["cert_days"] for d in ports.values() if d.get("cert_days") is not None), default=None)
        self.observe(f"cert:{node_id}", days is not None and days < CERT_DAYS, now, kind="cert", name=name, confirm=2, waits=(0.0, 86400.0), quiet=True,
                     repair=lambda: self.helper(node_id, "mend", what="door", timeout=90),
                     tell=lambda tr: {"title": t(f"El certificado de la {name} caduca en {max(0, days or 0):.0f} días", f"The certificate of {name} expires in {max(0, days or 0):.0f} days"), "actions": admin,
                                      "body": t("Tendría que haberse renovado solo. Si caduca, el móvil no abrirá nada.", "It should have renewed by itself. If it expires the phone will open nothing.")})
        left = (door["expires"] - now) / 86400 if door.get("expires") else None
        self.observe(f"key:{node_id}", left is not None and left < KEY_DAYS, now, kind="key", name=name, confirm=1, quiet=True,
                     tell=lambda tr: {"title": t(f"El acceso desde fuera a la {name} caduca en {left:.0f} días", f"Access to {name} from outside expires in {left:.0f} days"), "actions": admin,
                                      "body": t("En Tailscale, en el menú de esa máquina, elige «Disable key expiry». Es un minuto.", "In Tailscale, in the menu of that machine, choose “Disable key expiry”. It takes a minute.")})
        for p in door.get("phones") or []:
            pdays, recent = (p["expires"] - now) / 86400 if p.get("expires") else None, p.get("seen") and now - p["seen"] < 30 * 86400
            self.observe(f"phone:{p['name']}", bool(recent and pdays is not None and pdays < PHONE_DAYS), now, kind="key", name=str(p["name"]), confirm=1, quiet=True,
                         tell=lambda tr, p=p, pdays=pdays: {"title": t(f"El móvil pierde el acceso en {pdays:.0f} días", f"The phone loses access in {pdays:.0f} days"), "actions": [],
                                                            "body": t(f"Abre Tailscale en {p['name']} y vuelve a entrar.", f"Open Tailscale on {p['name']} and sign in again.")})

    # ------------------------------------------------------------------ heat
    def _brake(self, node_id: str, look: dict[str, Any], now: float) -> None:
        """What the brake of that Spark did goes to the diary; a brake that has stopped is started again."""
        cool, name = look.get("cool"), self.name(node_id)
        if not cool:
            return
        last, told = cool.get("last") or {}, self.data.setdefault("braked", {})
        if last.get("to") and last["to"] > told.get(node_id, self.data["since"]) and last["to"] - last["from"] > 60:
            told[node_id] = last["to"]
            self.write("brake", f"brake:{node_id}", name, last["from"], ended=last["to"], peak=last.get("peak_c"), minor=last["to"] - last["from"] < 1800)
        self.observe(f"brake:{node_id}", not cool["alive"] and self.opt("brake"), now, kind="brake-off", name=name, confirm=3, quiet=True, repair=lambda: self.install([node_id], lookouts=False))

    def _heat(self, now: float) -> None:
        """The brake holds the clocks inside each Spark. When even that is not enough, the model rests; a machine that goes off from heat does not come back by itself."""
        for r in self.s.thermal.status()["sparks"]:
            cool = (self.looks.get(r["id"]) or {}).get("cool") or {}
            node = self.s.cluster.nodes.get(r["id"])
            board = max(((node.metrics or {}).get("cpu") or {}).get("temp_c") or 0 if node else 0, cool.get("board_c") or 0 if cool.get("alive") else 0)
            peak, braked = max(r.get("temp_c") or 0, board), bool(cool.get("alive") and cool.get("clocks"))
            hot = r["level"] == "pause" or board >= HOT_BOARD_C or bool(braked and (cool.get("level") or 0) >= 4)
            want = self.data.get("wanted")
            serving = bool(want and r["id"] in self._recipe_nodes(want["recipe"]) and self._model_runs(want["recipe"]))
            tr = self.data["troubles"].get(f"heat:{r['id']}") or {}

            def words(tr: dict[str, Any], r: Any = r, peak: float = peak, serving: bool = serving) -> dict[str, Any]:
                rested = tr.get("tries") or 0
                return {"title": t(f"La {r['name']} no se enfría: {peak:.0f} °C", f"{r['name']} does not cool down: {peak:.0f} °C"),
                        "body": t(f"El modelo ha descansado {rested} veces y vuelve a pasar. Necesita aire." if rested else "No es el modelo: es otro trabajo que corre en ella.",
                                  f"The model has rested {rested} times and it happens again. It needs air." if rested else "It is not the model: another job runs there."),
                        "actions": [{"id": "leave", "label": t("Dejar el modelo parado", "Leave the model unloaded"), "do": "leave", "args": {}}] if serving else []}

            self.observe(f"heat:{r['id']}", None if r["level"] == "unknown" and not board else hot, now, kind="heat", name=r["name"], peak=max(peak, tr.get("peak") or 0) if hot else tr.get("peak"),
                         after_s=60.0 if peak >= HOT_BOARD_C else 180.0, confirm=2, good=8, waits=HEAT_WAITS if serving else (), repair=(lambda r=r: self.rest(r["id"])) if serving else None, tell=words,
                         tell_after_s=600.0)
