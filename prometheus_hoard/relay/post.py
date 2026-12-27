# prometheus:relay
"""The post: which Spark runs Faustus and Hermes, since when, and what happens when that Spark goes off.

One of these runs on every Spark (cron starts it again if it dies). They ask each other every few seconds, by all their addresses, what they know; nobody
gives orders to anybody: each one reads and decides about itself. What they keep is a *term*: a number, who is in charge and since when. The highest number
is the truth, it is written on the disk before anything starts, and no Spark starts the apps without being the one it names.

``home``     where the apps live. It sends the live copy (``flow.py``) to the Sparks that can carry on. After being off it does not start anything until another
             Spark has told it that nobody carried on meanwhile. If somebody did, it lends them its address and brings the work back when it is quiet.
``stand``    keeps the copy. When home gives no sign on any network for ten minutes, and another Spark does not see it either, it starts the apps with the copy.
``witness``  only remembers and answers.

In doubt nothing moves: a Spark that sees nobody and has no way out believes the one cut off is itself. Home stops its apps by itself in that case before the
ten minutes are over, so there are never two writing.

Standard library only (and ``webpush.py`` beside it to tell the phone).

    post.py serve | tick | restart | remove | status | may-start <app> | move <Spark> | back | here | rehearse | address
    post.py lookout off|back                 what ``lookout.py`` calls
    post.py unit <start|stop|is-active...> <service>   what a trip folder asks here instead of to systemctl
    post.py rest <n> | cede <n> | take <n>   what home asks of the one in charge, over its own SSH"""

from __future__ import annotations

import contextlib
import fcntl
import http.client
import json
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flow  # noqa: E402
import trip  # noqa: E402
from carry import WAITING, Mover, roots_of  # noqa: E402
from ground import HERE, Own, Units, ask, boot_id, clock, full, healthy, knock, load, ping, room, save, talking, uptime, way_out  # noqa: E402

CRON = "# prometheus-relay"
LOOK_S = 5.0
NOBODY = "-"                                     # the apps were taken out of here on purpose (to the PC): nobody goes on with an old copy
REST_S = 900.0                                   # how long the one in charge waits, stopped, for home to finish bringing the work back
HEALTH_S = 300.0
PATIENCE_S = 3600.0                              # an app that watches things never stops writing: after this long, home only waits for nobody to be in a conversation
TURNS = {"faustus": "/api/chat/activity"}        # where an app says what it is answering now
TRIP_ROOM = 3 * 10**9                            # with less memory than this the Hub waits: Faustus and Hermes come first


class Post:
    def __init__(self, conf, *, wall=time.time, mono=time.monotonic, apps=None, look_at=None, out=way_out, push=None, mover=None):
        self.conf, self.me, self.home, self.nodes = conf, conf["me"], conf["home"], conf["nodes"]
        self.role = self.nodes[self.me]["role"]
        self.off_s, self.look_s = conf["off_s"], conf.get("look_s") or LOOK_S      # every other wait is a part of these two
        self.wall, self.mono, self.out = wall, mono, out
        self.busy_at, self.busy_said = -1e9, False
        self.core, self.boot, own = conf["apps"], boot_id(), conf.get("hands", "units" if self.role == "home" else "own") == "own"
        self.hands = apps or trip.Hands(Own(conf) if own else Units(conf), trip.Trip(conf, own))
        self.look_at = look_at or self._look_at
        self.push = push or self._push
        self.lock = threading.RLock()
        self.term = load("term.json") or {"n": 1, "holder": self.home, "since": wall(), "why": "first", "served": True}
        save("term.json", self.term)
        self.ack, self.intent, self.asked = load("ack.json"), None, 0.0
        self.views, self.seen, self.heard = {}, {}, {}
        self.born, self.phase, self.job, self.why = mono(), "", None, ""
        self.cleared = (load("cleared.json", {}) or {}).get("boot") == self.boot
        self.owe = not self.cleared                # what the guard did not let start at boot has to be started once it is clear
        self.rest_s = conf.get("rest_s") or REST_S
        self.asking, self.rest, self.order, self.tried_back, self.failed_at = mono(), 0.0, "", -1e9, -1e9
        self.flows: dict[str, dict] = {}
        self.told = load("told.json", {}) or {}
        self.doored, self.doorman = -1e9, None
        self.wanted, self.wanted_at, self.trip_up, self.yielded, self.trip_tried = True, -1e9, False, -1e9, mono()
        self.mover = mover or Mover(self)
        self.pool = ThreadPoolExecutor(16)
        self.stopping = threading.Event()

    @property
    def apps(self):
        """Faustus and Hermes, and the Hub with its apps while they are on a trip here (``trip.py``)."""
        return trip.apps(self.conf, "home" if self.role == "home" else "data" if self.term["holder"] == self.me else "ready")

    def names(self, up=True):
        more = [a for a in self.apps if a["id"] == trip.ID] if self.trip_up or not up else []
        rows = [[a["name"] for a in [*self.core, *more]], [a.get("name_en") or a["name"] for a in [*self.core, *more]]]
        return tuple(", ".join(r[:-1]) + (word if len(r) > 1 else "") + r[-1] for r, word in zip(rows, (" y ", " and ")))

    # ------------------------------------------------------------------ what is known of the others
    def _look_at(self, name):
        """``(what its post says, whether the machine is on)``, by every address it has."""
        node = self.nodes[name]
        hosts = node["hosts"]
        for view in self.pool.map(lambda h: ask(h, node.get("port") or self.conf["port"]), hosts):
            if view and view.get("me") == name:
                return view, True
        if any(self.pool.map(lambda h: knock(h, node.get("knock") or 22, 2.5, self.conf.get("refusal", True)), hosts)):
            return None, True
        return None, self.conf.get("ping", True) and any(self.pool.map(ping, hosts))

    def look(self):
        for name in self.nodes:
            if name == self.me:
                continue
            view, on = self.look_at(name)
            now = self.mono()
            if on:
                self.seen[name] = now
            if view:
                self.views[name], self.heard[name] = view, now
        self.learn()
        self.agree()

    def gone(self, name):
        """Seconds without a sign of a machine; it never counts from before this post was up."""
        return 0.0 if name == self.me else self.mono() - max(self.seen.get(name, self.born), self.born)

    def fresh(self, name):
        return self.views[name] if name in self.heard and self.mono() - self.heard[name] < 4 * self.look_s else None

    def peers(self, *without):
        return [v for v in (self.fresh(n) for n in self.nodes if n != self.me and n not in without) if v]

    def order_of(self, name):
        return self.nodes.get(name, {}).get("order", 99)

    def learn(self):
        with self.lock:
            for v in self.peers():
                t = v["term"]
                key = (-t["n"], t["since"], t["holder"])
                if key < (-self.term["n"], self.term["since"], self.term["holder"]):
                    self.write(t, "learnt from " + v["me"])
                elif t["n"] == self.term["n"] and t["holder"] == self.term["holder"] == v["me"] and t != self.term:
                    self.write(t)

    def agree(self):
        """Another Spark wants to carry on. It is told yes, for good, only if from here the one it replaces does not give a sign either."""
        if self.role == "home":
            return
        with self.lock:
            for v in self.peers():
                i = v.get("intent")
                if not i or i["n"] != self.term["n"] + 1 or i["instead"] == self.me or self.gone(i["instead"]) < self.off_s / 2:
                    continue
                if self.intent and self.order_of(self.me) < self.order_of(i["holder"]):
                    continue
                if self.ack and self.ack["n"] == i["n"] and self.ack["holder"] != i["holder"] and self.fresh(self.ack["holder"]):
                    continue
                self.intent = None
                if self.ack != {"n": i["n"], "holder": i["holder"]}:
                    self.ack = {"n": i["n"], "holder": i["holder"]}
                    save("ack.json", self.ack)

    def write(self, term, why=""):
        """The term goes to the disk before anything is done with it."""
        with self.lock:
            moved = (term["n"], term["holder"]) != (self.term["n"], self.term["holder"])
            save("term.json", term)
            self.term = term
            if moved:
                self.intent, self.rest, self.trip_up = None, 0.0, False
                self.log(f"term {term['n']}: {term['holder']}" + (f" ({why})" if why else ""))

    def log(self, text):
        with contextlib.suppress(OSError):
            path = os.path.join(HERE, "post.log")
            if os.path.exists(path) and os.path.getsize(path) > 2_000_000:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%F %T')} {text}\n")

    # ------------------------------------------------------------------ what this one says
    def copy(self):
        said = load("live.json", {}) or {}
        if not said.get("at"):
            return None
        return {"at": said["at"], "until": min([said["at"], *(said.get("late") or {}).values()]), "from": said.get("from"), "tried": (load("tried.json", {}) or {}).get("at"),
                "tried_ok": (load("tried.json", {}) or {}).get("ok")}

    def quiet(self):
        """Seconds since the last thing written that matters."""
        last = 0.0
        for a in self.core:
            for v in a.get("vital") or []:
                for tail in ("", "-wal"):
                    with contextlib.suppress(OSError):
                        last = max(last, os.path.getmtime(os.path.join(full(a["root"]), a["data"], v + tail)))
        return max(0.0, self.wall() - last) if last else None

    def busy(self):
        """Is somebody waiting for an answer? Asked at most every ten seconds; an app that does not say it is taken as free."""
        if self.mono() - self.busy_at > 10:
            self.busy_at, self.busy_said = self.mono(), any(talking(a, TURNS[a["id"]]) for a in self.core if a["id"] in TURNS)
        return self.busy_said

    def view(self):
        with self.lock:
            out = {"me": self.me, "role": self.role, "at": self.wall(), "up": round(uptime()), "term": self.term, "intent": self.intent, "ack": self.ack, "phase": self.phase, "why": self.why,
                   "gone": {n: round(self.gone(n)) for n in self.nodes if n != self.me}, "on": self.mono() - self.born}
            if self.role == "stand":
                out["copy"] = self.copy()
                out["address"] = (self.mover.tail or {}).get("url") or (None if self.conf.get("address") is None else "")
            if self.term["holder"] == self.me:
                out["quiet"], out["busy"], out["who"] = self.quiet(), self.busy(), self.names(up=False)
                out["apps"] = {a["id"]: self.hands.running(a) for a in self.apps}
                if trip.ID in out["apps"]:
                    r = trip.record(trip.folder(self.conf["trip"]))
                    out["trip"] = {"epoch": r.get("epoch"), "hub": r.get("hub"), "phase": r.get("phase"), "name": (load("trip.json", {}) or {}).get("name") or ""}
            if self.role == "home":
                out["flows"] = {n: {k: f.get(k) for k in ("at", "sent", "late", "seconds", "error", "kit", "kit_error")} for n, f in self.flows.items()}
        return out

    # ------------------------------------------------------------------ telling the phone
    def _push(self, message):
        sys.path.insert(0, os.path.dirname(HERE))
        import webpush
        keys = self.conf.get("phone") or {}
        for base in ([os.path.join(HERE, "live", "faustus")] if self.role == "stand" else []) + [os.path.join(full(a["root"]), a["data"]) for a in self.core if a["id"] == "faustus"]:
            with contextlib.suppress(OSError, ValueError, KeyError):      # the phone may have renewed its subscription since this was installed
                with open(os.path.join(base, "push", "vapid.json"), encoding="utf-8") as a, open(os.path.join(base, "push", "subscriptions.json"), encoding="utf-8") as b:
                    keys = {"vapid": json.load(a), "phones": json.load(b)["subscriptions"]}
                    break
        return webpush.tell(keys, message)

    def tell(self, key, es, en, url=""):
        """One notice per thing that happens; the next one about the same replaces it on the phone. Without internet it waits for the next turn."""
        if self.told.get("key") == key and self.told.get("ok"):
            return
        title, body = es if self.conf.get("lang", "es") == "es" else en
        try:
            ok = bool(self.push({"title": title, "body": body, "url": url or self.conf.get("url") or "/", "kind": "house", "id": "relay"}).get("ok"))
        except Exception as exc:  # noqa: BLE001 - a notice that cannot be sent is tried again, it never stops the post
            self.log(f"notice: {type(exc).__name__}: {exc}"[:200])
            ok = False
        self.told = {"key": key, "ok": ok, "at": self.wall(), "title": title, "body": body}
        save("told.json", self.told)
        self.log(("told: " if ok else "could not tell: ") + title)

    # ------------------------------------------------------------------ one turn
    def turn(self):
        self.look()
        if self.role == "stand" and self.conf.get("address") is not None and self.mono() - self.doored > 60 and not (self.doorman and self.doorman.is_alive()):
            self.doored = self.mono()              # in a thread of its own: the private network may take its time
            self.doorman = threading.Thread(target=self.mover.keep_door, daemon=True, name="relay-door")
            self.doorman.start()
        if self.job and self.job.is_alive():
            return
        {"home": self.at_home, "stand": self.stand}.get(self.role, lambda: None)()

    def start_job(self, what, *args):
        def run():
            try:
                what(*args)
            except Exception as exc:  # noqa: BLE001 - what failed is said and the next turn decides
                self.why = f"{type(exc).__name__}: {exc}"[:300]
                self.log(f"{getattr(what, '__name__', what)}: {self.why}")
            finally:
                self.phase = ""
        with self.lock:                            # one at a time, whoever asks: the turn or somebody from this machine
            if self.job and self.job.is_alive():
                return False
            self.job = threading.Thread(target=run, daemon=True, name="relay-job")
            self.job.start()
            return True

    # ------------------------------------------------------------------ on a Spark that can carry on
    def usable(self):
        c = self.copy()
        return c if c and all(os.path.isfile(os.path.join(HERE, "live", a["id"], v)) for a in self.core for v in a.get("vital") or []) and os.path.isdir(os.path.join(HERE, "live", self.core[0]["id"])) else None

    def stand(self):
        t = self.term
        if t["holder"] == self.me:
            return self.carry_on()
        if t["holder"] == NOBODY:
            self.intent = None
            return None
        for a in self.apps:                       # another one is in charge: nothing of this may be running here
            if self.hands.running(a):
                self.hands.stop(a)
        off_s, target = self.off_s, t["holder"]
        empty = target != self.home and (t.get("failed") or not t.get("served"))       # it took charge and never got to write anything
        gone = self.gone(self.home) if empty else min(self.gone(target), self.gone(self.home))
        if target != self.home and not empty and gone >= off_s:
            self.why = "the one in charge is off and its work is not here"
            return self.tell(f"both-{t['n']}", (f"Tampoco contesta la {target}", f"Tenía lo escrito desde las {clock(t['since'])}. No sigo desde otra para no partir tus datos en dos: hay que encender la {target} o la {self.home}."),
                             (f"{target} does not answer either", f"It had what was written since {clock(t['since'])}. Nobody carries on elsewhere so your data is not split in two: switch on {target} or {self.home}."))
        first = [n for n, d in self.nodes.items() if d["role"] == "stand" and d["order"] < self.order_of(self.me) and not (empty and n == target)]
        need = off_s + sum(off_s * (0.3 if self.fresh(n) else 0.05) for n in first)
        if gone < need:
            self.intent = None
            return None
        if self.mono() - self.failed_at < 6 * off_s:
            return None                           # it already tried and could not
        copy = self.usable()
        if not copy:
            self.why = "there is no copy here"       # whoever called this program tells the phone, then
            return None
        with self.lock:
            if not self.intent:
                if self.ack and self.ack["n"] == t["n"] + 1 and self.ack["holder"] != self.me and self.fresh(self.ack["holder"]):
                    return None                    # word given to another one that is still there
                self.intent, self.asked = {"n": t["n"] + 1, "holder": self.me, "instead": self.home if empty else target, "at": self.wall()}, self.mono()
        if self.mono() - self.asked < 3 * self.look_s:
            return None
        others = self.peers(target, self.home)
        if any((v.get("gone") or {}).get(self.home, 1e9) < off_s / 10 for v in others):
            self.why = "another Spark still sees it"
            return self.tell(f"doubt-{t['n']}", (f"No veo la {self.home}, pero otra Spark sí", "No muevo nada."), (f"{self.home} is out of sight from here, but another Spark sees it", "Nothing moves.")) if gone > 3 * off_s else None
        yes = any(v.get("ack") == {"n": t["n"] + 1, "holder": self.me} for v in others) if others else self.out()
        if (self.mover.tail or {}).get("home") and gone < 3 * off_s:
            self.why = "from outside, home is still on the network"
            return None
        if not yes:
            self.why = "waiting for another Spark to agree" if others else "nobody in sight and no way out: the one cut off is this one"
            return None
        self.why = ""
        with self.lock:
            self.write({"n": t["n"] + 1, "holder": self.me, "since": self.wall(), "why": "off", "from": target, "until": copy["until"], "gone_at": self.wall() - gone, "served": False})
            return self.start_job(self.take_over)

    def mark(self, **more):
        self.write({**self.term, **more})

    def take_over(self):
        """The copy becomes the data and the apps start. If they do not, this Spark says so and does not try again by itself."""
        n, planned = self.term["n"], self.term.get("why") == "moved"
        try:
            self.phase = "copy"
            notes = self.mover.put_copy_in_place()
            if self.term["n"] != n:
                return
            self.phase = "start"
            self.mark(served=True, notes=notes)
            for a in self.core:
                bad = self.hands.start(a)
                if bad:
                    raise RuntimeError(f"{a['id']}: {bad}")
            self.wait_healthy()
        except Exception as exc:
            self.failed_at = self.mono()
            for a in self.apps:
                self.hands.stop(a)
            self.mark(failed=f"{type(exc).__name__}: {exc}"[:300], served=False)
            if not planned:
                self.tell(f"failed-{n}", (f"La {self.home} no responde y la {self.me} no ha podido seguir", "Nada se ha perdido. Lo intenta la siguiente Spark; si no, hay que pulsar el botón."),
                          (f"{self.home} does not answer and {self.me} could not carry on", "Nothing is lost. The next Spark tries; if not, somebody has to press the button."))
            raise
        for a in self.apps:
            if a["id"] == trip.ID:
                self.start_trip(a)
        self.phase = "door"
        door = self.mover.door()
        self.mark(ready=self.wall(), door=door)
        self.tell_carrying(planned)

    def start_trip(self, app):
        """After the others, and without them depending on it: what fails here is said, and tried again."""
        self.phase, self.trip_tried = "trip", self.mono()
        bad = f"only {room() / 1e9:.1f} GB of memory left" if self.role == "stand" and room() < TRIP_ROOM else self.hands.start(app)
        end = self.mono() + (self.conf.get("health_s") or HEALTH_S)
        while not bad and self.hands.wanted(app) and self.mono() < end and not healthy(app):
            time.sleep(1)
        self.trip_up = not bad and self.hands.wanted(app) and healthy(app)
        if not self.trip_up and self.hands.wanted(app):
            self.log(f"the Hub of the trip did not start: {bad or 'no answer'}")
            self.mark(notes=[*(self.term.get("notes") or []), f"trip: {bad or 'no answer'}"])

    def wait_healthy(self, limit=None):
        end = self.mono() + (limit or self.conf.get("health_s") or HEALTH_S)
        left = list(self.core)
        while left and self.mono() < end:
            left = [a for a in left if not healthy(a)]
            if left:
                for a in left:
                    if not self.hands.running(a):
                        raise RuntimeError(f"{a['id']} closed while starting")
                time.sleep(1)
        if left:
            raise RuntimeError(", ".join(a["id"] for a in left) + " did not answer")

    def tell_carrying(self, planned=False):
        t, (names, names_en) = self.term, self.names()
        src = t.get("from")
        name = (load("trip.json", {}) or {}).get("name") if self.trip_up else ""
        hub = f"{name}:{self.conf['trip']['port']}" if name else ""
        lost = max(0.0, t.get("gone_at", t["since"]) - t.get("until", t["since"]))
        es = [f"Con todo hasta las {clock(t['until'])}." if t.get("until") else "", "" if planned else f"Hay que encender la {src} con su botón; hasta entonces no hay modelo.",
              "" if (t.get("door") or {}).get("ok") else "Desde fuera de casa aún no se puede abrir.", f"El Hub, en {hub}." if hub else ""]
        en = [f"With everything up to {clock(t['until'])}." if t.get("until") else "", "" if planned else f"{src} still needs its button pressed; there is no model until then.",
              "" if (t.get("door") or {}).get("ok") else "It cannot be opened from outside home yet.", f"The Hub, at {hub}." if hub else ""]
        self.log(f"carrying on; what may be missing: {lost:.0f} s")
        self.tell(f"carry-{t['n']}", (f"{names} siguen en la {self.me}" if planned else f"La {src} no contesta. {names} siguen en la {self.me}", " ".join(x for x in es if x)),
                  (f"{names_en} go on in {self.me}" if planned else f"{src} does not answer. {names_en} go on in {self.me}", " ".join(x for x in en if x)), (t.get("door") or {}).get("url") or "")

    def carry_on(self):
        t = self.term
        if t.get("failed"):
            return None
        with self.lock:
            if self.rest:
                if self.mono() < self.rest:
                    return None
                self.rest = 0.0
                self.log("home did not finish bringing the work back: going on here")
            if not t.get("served"):                # the post died in the middle of taking over
                return self.start_job(self.take_over)
            for a in self.apps:
                self.hands.keep(a)
                if a["id"] == trip.ID and self.hands.wanted(a) and self.mono() - self.trip_tried > self.off_s and not self.hands.running(a):
                    return self.start_job(self.start_trip, a)
        if not self.told.get("ok") and t.get("ready"):
            self.tell_carrying(t.get("why") == "moved")
        return None

    # ------------------------------------------------------------------ at home
    def sure(self):
        """Whether nobody can have carried on while this machine was off or cut off."""
        if not load("armed.json"):
            return "no other Spark has a copy"
        if self.peers():
            return "another Spark says so"
        seen = (load("alive.json", {}) or {}).get("at")      # the last time the others could see it
        gap = self.wall() - seen if seen else None
        if gap is not None and 0 <= gap < self.off_s * 0.8:
            return "it was off too little"
        for name in self.nodes:                    # its machine is on but its post does not answer: its disk does
            if name != self.me and self.gone(name) < 3 * self.look_s:
                said = self.mover.over_ssh(name, "status", timeout=20)
                if said and isinstance(said.get("term"), dict):
                    self.views[name], self.heard[name] = {**said, "me": name}, self.mono()
                    self.learn()
                    return "another Spark has it written"
        return ""

    def at_home(self):
        if self.mono() - self.wanted_at > 6 * self.look_s:
            self.wanted_at, before = self.mono(), self.wanted
            self.wanted = any(self.hands.wanted(a) for a in self.core)
            if self.conf.get("trip"):
                trip.lay_witness(self.conf["trip"])
            mine, now = self.term["holder"] == self.me and self.cleared, {"holder": self.me, "since": self.wall(), "served": True}
            if mine and not self.wanted and not before:       # their services were disabled: they live in the PC again
                self.mover.stop_flows()
                self.write({**now, "n": self.term["n"] + 1, "holder": NOBODY, "why": "taken away"})
            elif self.term["holder"] == NOBODY and self.wanted:
                self.write({**now, "n": self.term["n"] + 1, "why": "brought here"})
        if self.term["holder"] == NOBODY:
            return None
        if self.term["holder"] != self.me:
            return self.away()
        if not self.cleared:
            why = self.order == "here" and "somebody said so" or self.sure()
            if self.term["holder"] != self.me:
                return self.away()
            if not why:
                self.phase = "asking"
                if self.mono() - self.asking > self.off_s * 1.5:
                    self.mover.page("asking")
                    self.tell(f"asking-{self.term['n']}-{self.boot}", (f"La {self.me} ha vuelto y no sabe si otra siguió con tus datos", "Ninguna otra contesta. Faustus está parado hasta que contesten o lo digas tú en su página."),
                              (f"{self.me} is back and cannot tell whether another Spark went on with your data", "No other one answers. Faustus waits until they do or you say so on its page."), (self.conf.get("url") or "") + WAITING)
                return None
            self.log(f"clear to start: {why}")
            self.mover.close_page()
            self.cleared, self.order, self.phase = True, "", ""
            save("cleared.json", {"boot": self.boot, "at": self.wall()})
        alone = min((self.gone(n) for n in self.nodes if n != self.me), default=0.0)
        if alone > self.conf["lease_s"] and load("armed.json") and not self.out():      # before the others may carry on
            self.log("nobody in sight and no way out: stepping aside")
            self.cleared, self.owe, self.asking = False, True, self.mono()
            with contextlib.suppress(OSError):
                os.remove(os.path.join(HERE, "cleared.json"))
            for a in self.apps:
                self.hands.stop(a)
            return None
        if self.owe:
            self.owe = False
            for a in self.apps:
                if self.hands.wanted(a) and not self.hands.running(a):
                    self.log(f"start {a['id']}: {self.hands.start(a) or 'ok'}")
        self.mover.keep_flows()
        return None

    def away(self):
        """Home, but another Spark is in charge."""
        t, h = self.term, self.term["holder"]
        self.cleared = False
        for a in self.apps:
            if self.hands.running(a):
                self.log(f"stop {a['id']}: {h} is in charge")
                self.hands.stop(a)
        self.mover.stop_flows()
        there = self.fresh(h)
        if not there:
            self.phase = "lost"
            self.mover.page("lost")
            if self.mono() - self.born > self.off_s * 1.5 and self.gone(h) > self.off_s * 1.5:
                self.tell(f"lost-{t['n']}-{self.boot}", (f"La {self.me} ha vuelto, pero la {h} no contesta", f"La {h} tiene lo escrito desde las {clock(t['since'])}. Faustus espera a que vuelva, o sigue aquí sin eso si lo dices en su página."),
                          (f"{self.me} is back, but {h} does not answer", f"{h} has what was written since {clock(t['since'])}. Faustus waits for it, or goes on here without that if you say so on its page."), (self.conf.get("url") or "") + WAITING)
            if self.order == "here":
                self.order = ""
                self.write({"n": t["n"] + 1, "holder": self.me, "since": self.wall(), "why": "said", "from": h, "served": True})
                self.mover.close_page()
                self.cleared = self.owe = True
                save("cleared.json", {"boot": self.boot, "at": self.wall()})
            return None
        self.mover.close_page()
        for a in self.apps:                        # the record of the trip, for whoever asks this machine: another one went on with it
            r, on = trip.record(trip.folder(a)) if a["id"] == trip.ID else {}, there.get("trip") or {}
            if r.get("phase") == "active" and (on.get("epoch") or 0) > r.get("epoch", 0) and self.mono() - self.yielded > 60:
                self.yielded = self.mono()
                self.start_job(self.hands.trip.node, a, "yield", on["epoch"], h)
                return None
        now = there["term"] if there["term"]["n"] == t["n"] else t
        if now.get("failed") or not now.get("served"):
            if now.get("failed") or self.mono() - self.born > self.off_s / 5:
                self.start_job(self.mover.reclaim, h)
            return None
        self.mover.lend_address(h)
        self.phase = "waiting"
        falls = [x for x in (load("falls.json", []) or []) if self.wall() - x < 86400]
        up = self.mono() - self.born
        calm = (there.get("quiet") or 0) > self.conf["quiet_s"] or up > self.conf.get("patience_s", PATIENCE_S) and not there.get("busy")
        steady = up > self.conf["back_s"] and calm and len(falls) < 2 and t.get("why") != "moved"
        if self.order == "back" or (steady and self.conf.get("auto_back", True)):
            if self.order != "back" and self.mono() - self.tried_back < 3600:
                return None
            self.tried_back, self.order = self.mono(), ""
            return self.start_job(self.mover.bring_back, h)
        if len(falls) >= 2:
            self.tell(f"falls-{t['n']}", (f"La {self.me} se ha apagado {len(falls)} veces hoy", f"Me quedo en la {h}. Puedes volver a la {self.me} cuando quieras desde Vigilancia."),
                      (f"{self.me} has gone off {len(falls)} times today", f"Staying in {h}. You can go back to {self.me} whenever you want from the house page."))
        return None

    # ------------------------------------------------------------------ what is asked from this same machine
    def do(self, what, args):
        n = int(args.get("n") or 0)
        if what == "status":
            return self.view()
        if what in ("back", "here"):
            self.order = what
            return {"ok": True}
        if what == "move" and self.role == "home":
            if self.term["holder"] != self.me or not self.cleared:
                return {"ok": False, "error": f"{self.term['holder']} is in charge"}
            to = args.get("to") or min((n for n, d in self.nodes.items() if d["role"] == "stand"), key=self.order_of)
            if self.nodes.get(to, {}).get("role") != "stand" or not self.fresh(to):
                return {"ok": False, "error": f"{to} cannot carry on now"}
            if self.job and self.job.is_alive():
                return {"ok": False, "error": "busy"}
            self.start_job(self.mover.move, to)
            return {"ok": True, "to": to}
        if self.role != "stand":
            return {"ok": False, "error": "not here"}
        if what == "take":                         # home has stopped, the copy is whole, and it says so itself
            if n != self.term["n"] + 1 or self.term["holder"] != self.home:
                return {"ok": False, "error": f"this is term {self.term['n']}"}
            c = self.usable()
            if not c:
                return {"ok": False, "error": "there is no copy"}
            with self.lock:
                if self.job and self.job.is_alive():
                    return {"ok": False, "error": "busy"}
                self.write({"n": n, "holder": self.me, "since": self.wall(), "why": "moved", "from": self.home, "until": c["until"], "served": False})
                self.start_job(self.take_over)
            return {"ok": True}
        if self.term["holder"] != self.me:
            return {"ok": False, "error": f"{self.term['holder']} is in charge"}
        if what == "rest":
            r = trip.record(trip.folder(self.conf["trip"])) if any(a["id"] == trip.ID for a in self.apps) else {}
            if n != self.term["n"] or (self.job and self.job.is_alive()) or (r.get("hub") == "node" and r.get("phase") != "active"):
                return {"ok": False, "error": "busy" if n == self.term["n"] else f"this is term {self.term['n']}"}
            with self.lock:
                self.rest = self.mono() + self.rest_s
            left = [a["id"] for a in self.apps if not self.hands.stop(a)]
            if left:
                self.rest = 0.0
                return {"ok": False, "error": ", ".join(left) + " did not stop"}
            return {"ok": True, "until": self.wall() + self.rest_s}
        if what == "resume":
            self.rest = 0.0
            return {"ok": True}
        if what == "cede":
            served = self.term.get("served") and not self.term.get("failed")
            if n != self.term["n"] + 1 or (served and not self.rest) or (served and self.rest - self.mono() < 0.05 * self.rest_s):
                return {"ok": False, "error": "not resting"}
            for a in self.apps:
                self.hands.stop(a)
            self.write({"n": n, "holder": self.home, "since": self.wall(), "why": "back", "from": self.me, "served": True})
            if served:
                self.mover.data_becomes_copy()
            return {"ok": True}
        return {"ok": False, "error": "unknown"}

    # ------------------------------------------------------------------ life
    def serve(self):
        post = self

        class Door(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, value, code=200):
                data = json.dumps(value, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                self.answer(post.view())

            def do_POST(self):  # noqa: N802
                if self.client_address[0] != "127.0.0.1":       # from another machine only over SSH
                    return self.answer({"ok": False, "error": "only from this machine"}, 403)
                args = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                try:
                    return self.answer(post.do(self.path.strip("/"), args))
                except Exception as exc:  # noqa: BLE001 - whoever asked gets the reason
                    return self.answer({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]})
        server = ThreadingHTTPServer((self.conf.get("listen", "0.0.0.0"), self.conf["port"]), Door)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.log(f"{self.me} up as {self.role}, term {self.term['n']}: {self.term['holder']}")
        seen = (load("alive.json", {}) or {}).get("at")
        if self.role == "home" and seen and not self.cleared and self.wall() - seen > 6 * self.look_s:
            save("falls.json", [*((load("falls.json", []) or [])[-9:]), self.wall()])
        stamped = 0.0
        while not self.stopping.is_set():
            t0 = time.monotonic()
            try:
                self.turn()
            except Exception as exc:  # noqa: BLE001 - one bad turn does not end the watch
                self.log(f"turn: {type(exc).__name__}: {exc}"[:300])
            # From here it is measured for how long nobody saw this machine: only while somebody does, and only while it is clear.
            if t0 - stamped >= self.look_s and self.cleared and self.peers():
                stamped, ago = t0, min(self.mono() - self.heard[n] for n in self.heard)
                with contextlib.suppress(OSError):
                    with open(os.path.join(HERE, "alive.tmp"), "w", encoding="ascii") as fh:
                        json.dump({"at": self.wall() - ago}, fh)
                    os.replace(os.path.join(HERE, "alive.tmp"), os.path.join(HERE, "alive.json"))
            self.stopping.wait(max(0.1, self.look_s - (time.monotonic() - t0)))
        self.mover.stop_flows()
        self.mover.close_page()
        self.mover.lend_address("")


# ============================================================================================ commands
def here(conf, what, args=None, timeout=300.0):
    """Ask the post of this machine. None when it is not up."""
    conn = http.client.HTTPConnection("127.0.0.1", conf["port"], timeout=timeout)
    try:
        conn.request("POST", "/" + what, json.dumps(args or {}), {"Content-Type": "application/json"})
        return json.loads(conn.getresponse().read())
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def tick(conf):
    """Cron: the post is up, or it is started."""
    with open(os.path.join(HERE, "post.lock"), "a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
    log = open(os.path.join(HERE, "post.err"), "ab")
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "serve"], stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    return True


def serve(conf):
    fh = open(os.path.join(HERE, "post.lock"), "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0
    with open(os.path.join(HERE, "post.pid"), "w", encoding="ascii") as out:
        out.write(str(os.getpid()))
    post = Post(conf)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: post.stopping.set())
    post.serve()
    os._exit(0)


def may_start(conf, wait=45.0):
    """Asked by the service of an app before it starts (``ExecCondition``). 0: yes. 1: another Spark is in charge, or nobody can tell yet; the post starts it later."""
    if not conf or not load("armed.json"):
        return 0
    term, me = load("term.json") or {"n": 0, "holder": conf["me"]}, conf["me"]
    if term["holder"] == NOBODY:
        return 0
    if term["holder"] != me:
        print(f"{term['holder']} is in charge since {clock(term['since'])}")
        return 1
    if (load("cleared.json", {}) or {}).get("boot") == boot_id():
        return 0
    seen = (load("alive.json", {}) or {}).get("at")
    if seen and 0 <= time.time() - seen < conf["off_s"] * 0.8:
        return 0
    until = time.monotonic() + wait
    others = [(h, d.get("port") or conf["port"]) for n, d in conf["nodes"].items() if n != me for h in d["hosts"]]
    while True:
        with ThreadPoolExecutor(12) as pool:
            said = [v["term"] for v in pool.map(lambda x: ask(*x), others) if v]
        if said:
            best = max(said, key=lambda t: t["n"])
            if best["holder"] not in (me, NOBODY) and best["n"] >= term["n"]:
                print(f"{best['holder']} is in charge since {clock(best['since'])}")
                return 1
            return 0
        if time.monotonic() >= until:
            print("no other Spark answers: waiting to know whether one of them went on")
            return 1
        time.sleep(2)


def cron(on=True):
    old = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout.splitlines()
    line = f"* * * * * /usr/bin/python3 {os.path.abspath(__file__)} tick >/dev/null 2>&1 {CRON}"
    new = [ln for ln in old if CRON not in ln] + ([line] if on else [])
    if new != old:
        subprocess.run(["crontab", "-"], input="\n".join(new) + "\n" if new else "", text=True, check=True)
    return new != old


def main(argv):
    conf, what = load("relay.json"), argv[0] if argv else ""
    if what == "may-start":
        try:
            return may_start(conf)
        except Exception as exc:  # noqa: BLE001 - a fault of this program does not keep the apps from their own home: only another one in charge does
            print(f"{type(exc).__name__}: {exc}")
            return 1 if (load("term.json") or {"holder": conf.get("me")}).get("holder") not in (conf.get("me"), NOBODY) else 0
    if not conf:
        print(json.dumps({"ok": False, "error": "relay.json is not there"}))
        return 1
    if what == "unit":                              # hands/systemctl of a trip folder
        return trip.Bench(conf).main(argv[1:])
    if what == "serve":
        return serve(conf)
    if what == "tick":
        tick(conf)
        return 0
    if what == "lookout":                           # 0: the telling is mine
        tick(conf)
        said = here(conf, "status", timeout=10) or {}
        return 0 if said.get("role") == "stand" and (said.get("copy") or said.get("term", {}).get("holder") == conf["me"]) else 1
    if what == "status":
        print(json.dumps(here(conf, "status", timeout=15) or {"me": conf["me"], "role": conf["nodes"][conf["me"]]["role"], "term": load("term.json"), "asleep": True}, ensure_ascii=False))
        return 0
    if what == "send":
        live = os.path.join(HERE, "live") if argv[1:] == ["live"] else None
        out = flow.Sender(flow.Source(roots_of(trip.apps(conf, "live" if live else "data"), live)), sys.stdin.buffer, sys.stdout.buffer)
        out.join()
        out.batch(whole=True)
        return 0
    if what == "sums":
        live = os.path.join(HERE, "live") if argv[1:] == ["live"] else None
        print(json.dumps({"ok": True, "sums": flow.sums(roots_of(trip.apps(conf, "live" if live else "data"), live))}))
        return 0
    if what in ("rehearse", "address"):
        post = type("Seen", (), {"conf": conf, "me": conf["me"], "wall": staticmethod(time.time)})()
        if what == "address":
            print(json.dumps(Mover(post).ask_address()))
            return 0
        print(json.dumps(Mover(post).rehearse(), ensure_ascii=False))
        return 0
    if what in ("restart", "remove"):               # the apps do not notice either
        said = {"ok": True, "changed": cron(what == "restart")}
        with contextlib.suppress(OSError, ValueError):
            with open(os.path.join(HERE, "post.pid"), encoding="ascii") as fh:
                pid = int(fh.read())
            with open(f"/proc/{pid}/cmdline", encoding="utf-8", errors="replace") as fh:
                if os.path.abspath(__file__) in fh.read().split("\0"):
                    os.kill(pid, signal.SIGTERM)
            for _ in range(150):
                if not os.path.exists(f"/proc/{pid}"):
                    break
                time.sleep(0.1)
        if what == "restart":
            tick(conf)
            for _ in range(100):
                if (here(conf, "status", timeout=5) or {}).get("me"):
                    break
                time.sleep(0.2)
            else:
                said = {"ok": False, "error": "the post does not start"}
        print(json.dumps(said))
        return 0
    if what in ("move", "back", "here", "rest", "cede", "take", "resume"):
        more = argv[1] if len(argv) > 1 else ""
        print(json.dumps(here(conf, what, {"to": more} if what == "move" else {"n": int(more or 0)}) or {"ok": False, "error": "the post is not up"}, ensure_ascii=False))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
