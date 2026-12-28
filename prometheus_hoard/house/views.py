"""What the page and the tools show, and what has to be true before leaving the house alone."""

from __future__ import annotations

import uuid
from typing import Any

from .checks import KEY_DAYS, short
from .words import happened, hour, join, pick, span, t


class Views:
    def ready(self) -> dict[str, Any]:
        """Everything that has to be true to go away, measured now, with what to do about what is not. ``ok`` None: it is not known, or it is on its way."""
        now, rows = self.clock(), []

        def add(key: str, ok: Any, text: Any, fix: Any = None, act: str = "") -> None:
            rows.append({"id": key, "ok": ok, "text": text, **({"fix": fix} if fix and ok is not True else {}), **({"act": act} if act and ok is not True else {})})

        off = [n.conf["name"] for n in self.nodes() if not n.online]
        add("sparks", not off, t("Las Sparks contestan" if not off else f"No contesta: {join(off, 'es')}", "The Sparks answer" if not off else f"No answer from {join(off, 'en')}"))
        here = self.here()
        add("here", bool(here), t(f"Prometheus vive en la {self.name(here)}" if here else "Prometheus corre en este PC: si se apaga, nadie vigila", f"Prometheus lives on {self.name(here)}" if here else "Prometheus runs on this PC: if it goes off nobody watches"))
        asked, (name, why) = self.data.get("asked") or {}, self.wanted()
        fresh = bool(name) and asked.get("state") == "ok" and now - asked.get("at", 0) < 60 * self.opt("ask_min") + 300
        add("model", True if fresh else None if why == "busy" else False,
            t(f"El modelo contesta en {asked.get('seconds') or 0:.1f} s".replace(".", ",") if fresh else "El modelo se está cargando, o las Sparks están en taller" if why == "busy" else "El modelo no está contestando" if name else "No hay ningún modelo cargado",
              f"The model answers in {asked.get('seconds') or 0:.1f} s" if fresh else "The model is loading, or the Sparks are a workshop" if why == "busy" else "The model is not answering" if name else "No model is loaded"))
        apps = [s for look in self.looks.values() for s in look.get("services") or [] if s.get("enabled") != "disabled" and not s["id"].startswith("hoard-travel")]
        if apps:
            ill = [short(s["title"]) for s in apps if s["state"] != "active" or (s.get("health") or {}).get("code") != 200]
            loose, every = [short(s["title"]) for s in apps if s.get("enabled") != "enabled"], [short(s["title"]) for s in apps]
            add("apps", not ill and not loose, t(f"No funciona: {join(ill, 'es')}" if ill else f"No arrancaría tras un corte de luz: {join(loose, 'es')}" if loose else f"{join(every, 'es')} funcionan y arrancan con la máquina",
                                                 f"Not working: {join(ill, 'en')}" if ill else f"Would not start after a power cut: {join(loose, 'en')}" if loose else f"{join(every, 'en')} work and start with the machine"))
        for d in [look["door"] for look in self.looks.values() if (look.get("door") or {}).get("doors")]:
            fine = d.get("state") == "Running" and d.get("online") and all(x.get("cert_days") is not None for x in d["doors"])
            left = (d["expires"] - now) / 86400 if d.get("expires") else None
            add("door", bool(fine and (left is None or left > KEY_DAYS)), t("La dirección privada funciona" + (f" y dura {left:.0f} días más" if left else "") if fine else "La dirección privada no funciona",
                                                                            "The private address works" + (f" and lasts {left:.0f} more days" if left else "") if fine else "The private address does not work"))
            for p in d.get("phones") or []:
                ago = now - p["seen"] if p.get("seen") else None
                on = ago is not None and ago < 86400
                add("phone-net", on, t(f"{p['name']} está en la red privada" if on else f"{p['name']} lleva {span(ago)} sin entrar en la red privada" if ago else f"{p['name']} nunca ha entrado en la red privada",
                                       f"{p['name']} is on the private network" if on else f"{p['name']} has not been on the private network for {span(ago)}" if ago else f"{p['name']} has never been on the private network"),
                    t("Abre Tailscale en el móvil, enciéndelo y entra en esta página desde él", "Open Tailscale on the phone, turn it on and open this page from it"))
        phone, test = self.phone.view(), self.data.get("phone_test") or {}
        tapped = bool(test.get("seen") and now - test["seen"] < 7 * 86400)
        add("phone", False if not phone["ready"] else True if tapped else None,
            t("Ningún móvil recibe avisos de Faustus" if not phone["ready"] else "Los avisos llegan al móvil" if tapped else "Falta comprobar que los avisos llegan al móvil",
              "No phone gets notices from Faustus" if not phone["ready"] else "Notices reach the phone" if tapped else "Check that notices reach the phone"),
            t("Manda una prueba y tócala en el móvil", "Send a test and tap it on the phone") if phone["ready"] else t("En el móvil: Faustus, Ajustes, Notificaciones", "On the phone: Faustus, Settings, Notifications"),
            "phone_test" if phone["ready"] else "")
        good = self.data["copy"].get("good")
        if self.copies.sources():
            add("copy", bool(good and now - good < 30 * 3600), t(f"Hay copia comprobada, hecha {hour(good, now)['es']}" if good else "Aún no hay ninguna copia de los datos", f"There is a proved copy, made {hour(good, now)['en']}" if good else "There is no copy of the data yet"),
                t("Haz una ahora: tarda unos minutos", "Make one now: it takes a few minutes"), "copy")
        far = [self.name(x) for x in self.data["lookouts"] if x != here]
        if here:
            add("lookouts", bool(far), t(f"{join(far, 'es')} vigilan a la {self.name(here)}" if len(far) > 1 else f"{far[0]} vigila a la {self.name(here)}" if far else f"Si la {self.name(here)} se apaga, nadie lo dirá",
                                         f"{join(far, 'en')} watch over {self.name(here)}" if len(far) > 1 else f"{far[0]} watches over {self.name(here)}" if far else f"If {self.name(here)} goes off nobody will say so"),
                t("Poner los vigías", "Put the lookouts in place"), "install")
        relay = self.s.relay.status() if here and getattr(self.s, "relay", None) else None
        if relay:                                                # somebody else can go on with the apps, or they are somewhere else already
            ready_on = [r for r in relay.get("sparks") or [] if r["role"] == "stand" and r.get("behind_s") is not None and r["behind_s"] < 600]
            add("relay", bool(relay["installed"] and (ready_on or relay.get("holder") != relay.get("home_name"))), relay["sentence"], t("Prepararlo", "Set it up") if not relay["installed"] else None, "" if relay["installed"] else "relay_install")
            line = [r for r in relay.get("sparks") or [] if r["role"] == "stand" and r.get("on")]
            if line:                                             # without it, the apps go on in the other Spark but nobody can open them from outside
                doors, home = [r["name"] for r in line if r.get("address")], relay.get("home_name") or ""
                add("relay-door", bool(doors), t(f"Con la {home} apagada, el móvil entra por la {join(doors, 'es')}" if doors else f"Con la {home} apagada, el móvil no podría abrir Faustus",
                                                 f"With {home} off, the phone goes in through {join(doors, 'en')}" if doors else f"With {home} off, the phone could not open Faustus"),
                    t("Dale una dirección a la Spark que sigue. Te toca aceptarla una vez", "Give the Spark that goes on an address. You accept it once") if not doors else None, "" if doors else "relay_address")
        self.pc_ready(add, now)
        cools = {n.id: (self.looks.get(n.id) or {}).get("cool") or {} for n in self.nodes()}
        bare = [self.name(k) for k, c in cools.items() if not c.get("alive")]
        weak = [self.name(k) for k, c in cools.items() if c.get("alive") and c.get("clocks") is False]
        if not self.opt("brake"):
            add("brake", None, t("El freno contra el calor está apagado", "The brake against heat is switched off"), t("Se enciende en Ajustes", "It is switched on in Settings"))
        else:
            add("brake", not bare and not weak, t(f"Sin freno contra el calor: {join(bare, 'es')}" if bare else f"El freno no puede bajar el reloj en {join(weak, 'es')}" if weak else "Todas frenan antes de apagarse por calor",
                                                  f"No brake against heat: {join(bare, 'en')}" if bare else f"The brake cannot lower the clock on {join(weak, 'en')}" if weak else "All of them slow down before the heat turns them off"),
                t("Ponerlo", "Install it") if bare else None, "install" if bare else "")
        tight = [v["name"] for k, v in self.data["troubles"].items() if k.startswith("disk:") and v.get("open")]
        add("disk", not tight, t("Hay disco de sobra" if not tight else f"Poco disco en {join(tight, 'es')}", "Plenty of disk" if not tight else f"Little disk on {join(tight, 'en')}"))
        left = [r for r in rows if r["ok"] is False]
        return {"ok": not left and all(r["ok"] for r in rows), "rows": rows, "left": len([r for r in rows if not r["ok"]])}

    def phone_test(self) -> dict[str, Any]:
        """A notice that proves the way to the phone when it is tapped there."""
        key = uuid.uuid4().hex[:8]
        self.data["phone_test"] = {"key": key, "at": self.clock(), "seen": None}
        res = self.phone.send(pick(t("Prueba de las Sparks", "Test from the Sparks"), self.lang()), pick(t("Tócala: así se sabe que llega y que se abre desde ahí.", "Tap it: that proves it arrives and opens from there."), self.lang()),
                              self.url() + f"?prueba={key}", key="test")
        self._save()
        return {"ok": res["ok"], "phones": [r["phone"] for r in res["results"] if r["ok"]], **({} if res["ok"] else {"error": res.get("error") or ", ".join(str(r["status"]) for r in res["results"])})}

    def phone_seen(self, key: str) -> dict[str, Any]:
        test = self.data.get("phone_test") or {}
        ok = bool(key and test.get("key") == key)
        if ok:
            test["seen"] = self.clock()
            self._save()
        return {"ok": ok}

    # ------------------------------------------------------------------ the page
    def waiting(self) -> list[dict[str, Any]]:
        """What could not be mended and waits for a person, in short."""
        return [{k: n.get(k) for k in ("id", "kind", "title", "body")} for n in self.data["notices"] if not n.get("closed")]

    def note_view(self, n: dict[str, Any]) -> dict[str, Any]:
        return {k: n.get(k) for k in ("id", "key", "kind", "t", "title", "body", "told", "way", "closed", "doing")} | {"actions": [{k: a.get(k) for k in ("id", "label", "url", "ask") if a.get(k)} for a in n["actions"]]}

    def _model_view(self) -> dict[str, Any]:
        name = (self.data.get("wanted") or {}).get("recipe")
        recipe = next((r for r in self.s.recipes.list() if r["name"] == name and "invalid" not in r), None) if name else None
        asked, shop = self.data.get("asked") if (self.data.get("asked") or {}).get("recipe") == name else None, self.s.workshop.outlook()
        state = "loading" if "load" in self._busy else "changing" if shop["changing"] else "workshop" if "workshop" in shop["modes"].values() else "none" if not name else \
            "bad" if "model" in self.data["troubles"] else (asked or {}).get("state") or "unknown"
        return {"recipe": name, "title": recipe["title"] if recipe else "", "state": state, "doing": (self._busy.get("load") or {}).get("what"), "asked": asked, "asks": self.data["asks"], "since": (self.data.get("wanted") or {}).get("since")}

    def _app_views(self) -> list[dict[str, Any]]:
        apps = []
        for node_id, look in self.looks.items():
            for s in [s for s in look.get("services") or [] if s.get("enabled") != "disabled"]:
                tr, health = self.data["troubles"].get(f"app:{node_id}/{s['id']}") or {}, s.get("health") or {}
                fine = s["state"] == "active" and health.get("code") == 200 and not tr.get("open")
                apps.append({"id": s["id"], "name": short(s.get("title") or s["id"]), "node": node_id, "state": "ok" if fine else "bad" if tr.get("open") else "wait", "ms": health.get("ms"), "since": s.get("since"),
                             "memory": s.get("memory"), "detail": tr.get("detail") or "", "mending": f"app:{node_id}/{s['id']}" in self._busy})
            for a in (look.get("trip") or {}).get("apps") or []:
                apps.append({"id": "viaje-" + a["id"], "name": short(a["name"]), "node": node_id, "state": "ok" if a.get("asleep") or a.get("state") in ("running", "healthy") else "wait", "asleep": a.get("asleep")})
        return apps

    def _spark_views(self) -> list[dict[str, Any]]:
        out = []
        for n in self.s.cluster.nodes.values():
            look, m = self.looks.get(n.id) or {}, n.metrics or {}
            root, cool = next((d for d in look.get("disks") or [] if d["path"] == "/"), None), look.get("cool") or {}
            past = self.data["disk"].get(f"disk:{n.id}")
            out.append({"id": n.id, "name": n.conf["name"], "online": n.online, "temp_c": (m.get("gpu") or {}).get("temp_c"), "board_c": (m.get("cpu") or {}).get("temp_c"), "up_s": look.get("up_s"),
                        "disk": {"free": root["free"], "total": root["total"], "days": self.days_left(past) if past else None} if root else None, "memory": look.get("memory"), "lookout": n.id in self.data["lookouts"],
                        "brake": {"on": bool(cool.get("alive")), "level": cool.get("level"), "clocks": cool.get("clocks"), "gpu_mhz": cool.get("gpu_mhz"), "paused": cool.get("paused"), "since": cool.get("since")} if cool else None})
        return out

    def status(self) -> dict[str, Any]:
        now, copy = self.clock(), self.data["copy"]
        last = copy.get("last") or {}

        def told(h: dict[str, Any]) -> Any:
            if h["kind"] == "restored":
                return t(f"{h['name']} volvió a la copia hecha {hour(h.get('made') or h['t'], now)['es']}", f"{h['name']} went back to the copy made {hour(h.get('made') or h['t'], now)['en']}")
            return happened(h, now)

        return {"now": now, "watching": bool(self.opt("watch")), "away": self.away(), "trip": self.on_trip(), "mode": self.opt("mode"), "hold": self.data["hold"] if self.held(now) else None, "here": self.here(),
                "model": self._model_view(), "apps": self._app_views(), "sparks": self._spark_views(), "notices": [self.note_view(n) for n in self.data["notices"] if not n.get("closed")],
                "log": [{"id": h["id"], "kind": h["kind"], "t": h["t"], "ended": h.get("ended"), "tries": h.get("tries"), "text": told(h)} for h in self.data["log"][:120] if not h.get("quiet")][:60],
                "copy": {"on": bool(self.opt("copy")), "at": self.opt("copy_at"), "good": copy.get("good"), "running": "copy" in self._busy, "keeper": self.name(copy["keeper"]) if copy.get("keeper") else "", "seconds": last.get("seconds"),
                         "apps": [{k: a.get(k) for k in ("app", "title", "stamp", "ok", "error", "files", "bytes", "sent", "dbs", "proof", "bad", "hurt", "node")} for a in last.get("apps") or []]},
                "door": [{"node": nid, **{k: look["door"].get(k) for k in ("state", "online", "name", "expires", "phones", "doors")}} for nid, look in self.looks.items() if look.get("door")],
                "net": next((look["net"] for look in self.looks.values() if look.get("net")), None), "lookouts": self.data["lookouts"], "brakes": self.data["brakes"], "pc": self.pc_view(),
                "report": {"when": self.opt("report"), "at": self.opt("report_at"), "last": self.data["report"].get("line"), "sent": self.data["report"].get("ok"), "today": self.line()}}
