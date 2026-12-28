"""The PC somebody handles from far away: is it really there? Its remote control (Tesla's Hoard) is asked through the private network, as the person would come
in, and from time to time for a whole proof: a picture of its screen turned into video and the live line opened. When it is not there it is woken over the
network, and the phone is told: whoever is far away has nothing else to know it by.

The PC mends itself (it has a watch of its own). What is left here is what it cannot do: switch on, and hear an order when nothing of its app answers. Its
watch comes for those orders every minute; they are signed with a key it gave, and it takes four words, never a command."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import socket
import ssl
import subprocess
import time
import urllib.parse
import uuid
from typing import Any, Callable, Optional

from ..errors import SparkError
from .words import hour, t

log = logging.getLogger("prometheus.house")

PC_S, FILM_S, FACTS_S = 60.0, 600.0, 3600.0
TELL_OFF_S, TELL_ILL_S = 300.0, 360.0       # Windows starts again in less; and its own watch needs a few minutes for what it can mend
AGAIN_S = 900.0
WAKE_WAITS = (0.0, 240.0, 900.0, 3600.0)
ORDER_S, BEAT_S = 600.0, 200.0
ORDERS = ("hand", "page", "tailscale", "restart")


# ------------------------------------------------------------------ asking
def _tailscale(*words: str, timeout: float = 8) -> str:
    try:
        return subprocess.run(["tailscale", *words], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def address(host: str) -> str:
    """Of a machine of the private network. Its names are not always known to the system of a Spark: Tailscale itself is asked then."""
    try:
        return socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except OSError:
        pass
    try:
        for peer in (json.loads(_tailscale("status", "--json") or "{}").get("Peer") or {}).values():
            if str(peer.get("DNSName") or "").rstrip(".").lower() == host.lower():
                return next(ip for ip in peer.get("TailscaleIPs") or [] if "." in ip)
    except (ValueError, StopIteration):
        pass
    return ""


def on_air(ip: str) -> bool:
    """Does that machine answer on the private network, whatever its programs do?"""
    return bool(ip) and "pong" in _tailscale("ping", "--c=2", "--timeout=3s", "--until-direct=false", ip, timeout=9)


def outside() -> bool:
    for where in (("1.1.1.1", 443), ("8.8.8.8", 443), ("9.9.9.9", 443)):
        try:
            socket.create_connection(where, 4).close()
            return True
        except OSError:
            continue
    return False


def look(url: str, said: dict[str, Any], *, line: bool = False, timeout: float = 45.0) -> dict[str, Any]:
    """One visit: ``state`` ok, ill (the machine is there and its remote control is not), off, or lost (it is this machine that has no network)."""
    parts = urllib.parse.urlsplit(url)
    host, port, began = parts.hostname or "", parts.port or 443, time.monotonic()
    out: dict[str, Any] = {"state": "off", "ms": None, "error": "", "reply": {}, "line": None}
    ip = address(host)
    try:
        if not ip:
            raise OSError("its name is not on the private network")
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl.create_default_context())
        conn._create_connection = lambda _where, *_a, **_k: socket.create_connection((ip, port), 8)      # the certificate is still checked by its name
        try:
            conn.request("POST", "/api/watched", json.dumps(said).encode(), {"Content-Type": "application/json", "Origin": f"https://{host}:{port}"})
            conn.sock.settimeout(timeout)
            reply = conn.getresponse()
            data = reply.read(1 << 20)
        finally:
            conn.close()
        if reply.status != 200:
            raise ValueError(f"HTTP {reply.status}")
        out["reply"] = json.loads(data)
        out["ms"] = round((time.monotonic() - began) * 1000)
        out["error"] = str(out["reply"].get("error") or (out["reply"].get("proof") or {}).get("error") or "")
        if line and not out["error"]:
            try:
                out["line"] = _line(host, port, ip)
            except Exception as exc:  # noqa: BLE001 - every way of not opening is the same for whoever wants to come in
                log.info("the live line: %s", exc)
                out["line"] = False
            out["error"] = "" if out["line"] else "the page answers and the live picture does not open"
        out["state"] = "ill" if out["error"] else "ok"
        return out
    except (OSError, ValueError, http.client.HTTPException, ssl.SSLError) as exc:
        out["error"] = str(exc) or type(exc).__name__
    out["state"] = "ill" if on_air(ip) else "off" if outside() else "lost"
    return out


def _line(host: str, port: int, ip: str) -> bool:
    """The live line opens and the hand of the PC greets, as for somebody who comes in."""
    from websockets.sync.client import connect
    with connect(f"wss://{host}:{port}/api/live?watch=1&name=watch", sock=socket.create_connection((ip, port), 8), server_hostname=host, origin=f"https://{host}:{port}", open_timeout=10,
                 close_timeout=3, max_size=1 << 22) as ws:
        return json.loads(ws.recv(timeout=12)).get("t") == "hello"


def sign(secret: str, order: dict[str, Any]) -> str:
    return hmac.new(secret.encode(), f"{order['id']}|{order['what']}|{order['at']}".encode(), hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ the part of the house
class Pc:
    pc_look: Callable[..., dict[str, Any]] = staticmethod(look)

    def _pc_data(self) -> dict[str, Any]:
        return self.data.setdefault("pc", {})

    def pc_name(self) -> str:
        return self.opt("pc_name") or "PC"

    def _pc(self, now: float) -> None:
        url, d = self.opt("pc_url"), self._pc_data()
        if not url:
            if d:
                self.forget("pc")
                self.data["pc"] = {}
            return
        found, self._pc_new = self._pc_new, None
        if found:
            self._pc_judge(found, now)
        if self._pc_job is None and now - d.get("asked", 0) >= PC_S:
            film = now - d.get("filmed", 0) >= FILM_S or "pc" in self.data["troubles"]
            facts = not d.get("cards") or now - d.get("facts", 0) >= FACTS_S
            d["asked"] = now
            tested = (self.data.get("phone_test") or {}).get("seen")

            def visit() -> None:
                try:
                    said = {"who": self.name(self.here()) if self.here() else self.host, "orders": self.base() + "/api/house/pc", "video": film, "facts": facts,
                            "phone": {"ready": bool(self.phone.view()["ready"]), "tested": bool(tested and now - tested < 30 * 86400)}, "wake": {"sent": d.get("woken")}}
                    got = self.pc_look(url, said, line=film)
                except Exception as exc:  # noqa: BLE001 - whoever watches must not fall; it says nothing either way
                    log.exception("house: the PC")
                    got = {"state": "lost", "error": str(exc), "reply": {}, "ms": None, "line": None}
                self._pc_new, self._pc_job = {**got, "film": film}, None
                self._wake.set()

            self._pc_job = visit
            self._pool.submit(visit)

    def _pc_judge(self, got: dict[str, Any], now: float) -> None:
        d, reply = self._pc_data(), got["reply"]
        d.update(state=got["state"], ms=got["ms"], error=got["error"][:300], at=now)
        if got["state"] == "ok":
            d["seen"] = now
            d["watch"] = {k: (reply.get("watch") or {}).get(k) for k in ("alive", "parts", "spare")}
            d["looking"], d["version"] = reply.get("looking"), reply.get("version")
            if got["film"]:
                d.update(filmed=now, film=(reply.get("proof") or {}).get("video"), line=got["line"])
        if reply.get("cards"):
            d.update(cards=reply["cards"], facts=now)
        if reply.get("orders_key"):
            d["key"] = reply["orders_key"]
        off = got["state"] == "off"
        bad = None if got["state"] == "lost" else got["state"] != "ok"
        self.observe("pc", bad, now, kind="pc", name=self.pc_name(), detail=got["error"], confirm=2, good=1, how="off" if off else "ill" if bad else None, repair=self.pc_wake if off and self._pc_macs() else None,
                     waits=WAKE_WAITS if off and self._pc_macs() else ())
        tr = self.data["troubles"].get("pc")
        if not bad or not tr or not tr.get("open") or self.held(now):
            return
        # The person knows long before the last try. After pressing a button of the notice there is a while for it to work.
        if not tr.get("notice"):
            if now - tr["since"] >= (TELL_OFF_S if off else TELL_ILL_S) and now - tr.get("told", 0) >= AGAIN_S:
                tr.update(notice=self.notice("pc", "pc", now, **self._pc_words(tr, now))["id"], told=now, said=tr["how"])
        elif tr.get("said") != tr["how"]:                        # it was off and now it is on without its remote control, or the other way round
            self.notice("pc", "pc", now, **self._pc_words(tr, now))
            tr["said"] = tr["how"]

    def _pc_words(self, tr: dict[str, Any], now: float) -> dict[str, Any]:
        name, since, macs, d = self.pc_name(), hour(tr["since"], now), self._pc_macs(), self._pc_data()
        es, en = since["es"].replace("a las", "las", 1), since["en"].replace("at ", "", 1)
        again = {"id": "restart", "label": t(f"Reiniciar el {name}", f"Restart the {name}"), "do": "pc", "args": {"what": "restart"}, "ask": t("Windows se cierra y vuelve a arrancar. Lo que no esté guardado se pierde.", "Windows closes and starts again. What is not saved is lost.")}
        if tr.get("how") == "off":
            tried = t(" Se ha intentado encender por la red." if tr.get("tries") else " Por Wi-Fi no se puede encender desde fuera.", " It has been tried to wake it over the network." if tr.get("tries") else " Over Wi-Fi it cannot be switched on from afar.")
            return {"title": t(f"El {name} no responde", f"The {name} does not answer"), "body": t(f"Desde {es}. Está apagado, suspendido o sin red." + tried["es"], f"Since {en}. It is off, asleep or without a network." + tried["en"]),
                    "actions": [{"id": "wake", "label": t("Encenderlo", "Switch it on"), "do": "pc", "args": {"what": "wake"}}] if macs else []}
        heard = now - (d.get("beat") or 0) < BEAT_S
        return {"title": t(f"No se puede entrar en el {name}", f"There is no way into the {name}"),
                "body": t(f"Desde {es}. Está encendido, pero su control remoto no contesta" + (" y no se arregla solo." if heard else "."), f"Since {en}. It is on, but its remote control does not answer" + (" and it does not mend itself." if heard else ".")),
                "actions": [{"id": "hand", "label": t("Arrancarlo otra vez", "Start it again"), "do": "pc", "args": {"what": "hand"}}, again] if d.get("key") else []}

    # ------------------------------------------------------------------ waking it and giving it orders
    def _pc_macs(self) -> list[dict[str, Any]]:
        """The adapters that had a cable the last time it was seen and that listen while it is off."""
        return [c for c in self._pc_data().get("cards") or [] if c.get("wakes") and c.get("up") and c.get("mac")]

    def pc_wake(self) -> dict[str, Any]:
        """The packet that switches a PC on, to every adapter with a cable, everywhere it may be heard from here."""
        d, cards = self._pc_data(), self._pc_macs()
        if not cards:
            raise SparkError("unavailable", "That PC cannot be woken: it has no network cable, or its adapter does not listen for it.")
        where = ["255.255.255.255"]
        for card in d.get("cards") or []:
            try:
                where.append(str(ipaddress.ip_interface(f"{card['ip']}/24").network.broadcast_address))
                where.append(card["ip"])
            except ValueError:
                continue
        where += [str(x) for x in self.opt("pc_wake_to")]
        for card in cards:
            self.s.power.wol(card["mac"], tuple(dict.fromkeys(where)))
        d["woken"] = self.clock()
        return {"ok": True, "sent_to": [c["name"] for c in cards]}

    def pc_order(self, what: str) -> dict[str, Any]:
        """Left for the watch of the PC, which comes every minute."""
        d = self._pc_data()
        if what == "wake":
            return self.pc_wake()
        if what not in ORDERS:
            raise SparkError("invalid", f"Unknown order {what!r}.", hint="One of: wake, " + ", ".join(ORDERS))
        if not d.get("key"):
            raise SparkError("unavailable", "That PC has not given its key yet: it has to answer once.")
        order = {"id": uuid.uuid4().hex[:12], "what": what, "at": round(self.clock(), 3)}
        d["order"] = {**order, "sign": sign(d["key"], order)}
        self._save()
        return {"ok": True, "id": order["id"], "heard": self.clock() - (d.get("beat") or 0) < BEAT_S}

    def pc_beat(self, said: dict[str, Any]) -> dict[str, Any]:
        """The watch of the PC has come: it says how it is and takes the order that waits, if there is one. It obeys each one once."""
        d, now = self._pc_data(), self.clock()
        if not self.opt("pc_url"):
            return {"order": None}
        parts = said.get("parts") if isinstance(said.get("parts"), dict) else {}
        d["beat"], d["parts"] = now, {str(k)[:20]: {"ok": (p or {}).get("ok"), "detail": str((p or {}).get("detail") or "")[:200]} for k, p in list(parts.items())[:8]}
        order = d.get("order")
        if order and now - order["at"] > ORDER_S:
            order = d["order"] = None
        if order and not order.get("taken"):
            order["taken"] = now
        return {"order": {k: order[k] for k in ("id", "what", "at", "sign")} if order else None}

    def pc_view(self) -> Optional[dict[str, Any]]:
        if not self.opt("pc_url"):
            return None
        d, now = self._pc_data(), self.clock()
        order = d.get("order") or {}
        return {"name": self.pc_name(), "url": self.opt("pc_url"), "state": d.get("state") or "unknown", "ms": d.get("ms"), "error": d.get("error") or "", "at": d.get("at"), "seen": d.get("seen"), "film": d.get("film"), "filmed": d.get("filmed"),
                "line": d.get("line"), "watch": bool(d.get("beat") and now - d["beat"] < BEAT_S), "parts": d.get("parts") or {}, "looking": d.get("looking"), "wakes": [c["name"] for c in self._pc_macs()],
                "woken": d.get("woken"), "orders": bool(d.get("key")), "order": {"what": order["what"], "at": order["at"], "taken": order.get("taken")} if order else None}

    def pc_ready(self, add: Callable[..., None], now: float) -> None:
        """Its rows of the list to check before leaving."""
        v = self.pc_view()
        if not v:
            return
        name, good, film = v["name"], v["state"] == "ok", v["film"] or {}
        add("pc", good, t(f"Se puede entrar en el {name}: contesta en {v['ms']} ms" + (f" y su pantalla sale en vídeo en {film['ms']} ms" if film else "") if good else f"No se puede entrar en el {name}: {v['error'] or 'aún no ha contestado'}",
                          f"There is a way into the {name}: it answers in {v['ms']} ms" + (f" and its screen comes out as video in {film['ms']} ms" if film else "") if good else f"There is no way into the {name}: {v['error'] or 'it has not answered yet'}"))
        add("pc-watch", v["watch"], t(f"El {name} se vigila a sí mismo y recoge las órdenes de aquí" if v["watch"] else f"El vigilante del {name} no da señales", f"The {name} watches itself and takes the orders from here" if v["watch"] else f"The watch of the {name} gives no sign"),
            t("Actualiza Tesla en el PC", "Update Tesla on the PC"))
        add("pc-wake", True if v["wakes"] else None, t(f"Se puede encender el {name} desde aquí" if v["wakes"] else f"El {name} no se puede encender desde aquí: está por Wi-Fi", f"The {name} can be switched on from here" if v["wakes"] else f"The {name} cannot be switched on from here: it is on Wi-Fi"),
            t("Conéctalo al router con un cable", "Connect it to the router with a cable"))
        away = self.opt("mode") == "away"
        add("pc-notices", True if away else None, t("Los avisos van directos al móvil" if away else f"Con el {name} encendido, los avisos de las Sparks van a su Hub. Los del {name} van siempre al móvil", "Notices go straight to the phone" if away else f"With the {name} on, the notices about the Sparks go to its Hub. Those about the {name} always go to the phone"),
            t("En Ajustes, Avisos, elige «Al móvil» mientras estés fuera", "In Settings, Notices, choose “To the phone” while you are away"))
