"""The house: every few seconds it knows how the Sparks, the model and the family's services are; what fails is confirmed, put right with patience
(each try waits longer than the one before) and written down; a person is told only when the tries are over or when nothing here can do it.

One trouble, one key (``app:spark3/hermes``, ``model``, ``spark:spark4``, ``disk:spark3``...), kept in ``<data>/house.json`` with its tries, so closing the app in
the middle changes nothing. Whoever brings something up keeps doing it: systemd restarts what falls, the Hub its own apps, the workshop its
return to the model. The house acts on what none of them sees (a service that is up and does not answer, a model that writes nonsense) and when
they give up.

``checks.py`` reads and judges, ``serving.py`` looks after the model, ``pc.py`` after the PC somebody handles from far away, ``night.py`` does the copy, the line of the day and the lookouts, ``views.py`` is what the page
and the tools show. Away or at home: with the PC's Hub around, the Hub says things as always. Without it for two hours, or on a trip, the phone does."""

from __future__ import annotations

import logging
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

from ..errors import SparkError
from ..hoard_link import fam_notify
from ..hoard_link.atomic import read_json, write_json_atomic
from ..transport import run_script
from . import model, webpush
from .checks import Checks
from .copies import Copies
from .night import Night
from .pc import Pc
from .phone import Phone
from .serving import Serving
from .views import Views
from .words import Text, happened, pick, t

log = logging.getLogger("prometheus.house")

TICK_S = 15.0
AWAY_S = 7200.0
WAITS = (0.0, 300.0, 900.0)
KEEP_LOG, KEEP_NOTICES = 400, 60


class House(Checks, Serving, Night, Pc, Views):
    def __init__(self, services: Any, path: Path, *, clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 asker: Callable[..., dict[str, Any]] = model.ask, sender: Callable[..., dict[str, Any]] = webpush.tell, here: str = "", hub: Any = fam_notify):
        self.s = services
        self.path = Path(path)
        self.clock, self.sleep = clock, sleep
        self.host = here or socket.gethostname()
        self.hub = hub
        self.looks: dict[str, dict[str, Any]] = {}
        self._looked: dict[str, float] = {}
        self._net_at: dict[str, float] = {}
        self._deep_at: dict[str, float] = {}
        self._busy: dict[str, dict[str, Any]] = {}              # what is being repaired, asked or copied now
        self._list: Optional[dict[str, Any]] = None
        self._ask_at = self._pulse_far = 0.0
        self._pc_job: Optional[Callable[[], None]] = None        # a visit to the PC that is under way, and what the last one found
        self._pc_new: Optional[dict[str, Any]] = None
        self._lock = threading.RLock()
        self._stop, self._wake = threading.Event(), threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="house")
        raw, now = read_json(self.path, default={}) or {}, clock()
        self.data: dict[str, Any] = {"since": now, "wanted": None, "resting": None, "boots": {}, "known": {}, "doors": [], "disk": {}, "sizes": {}, "troubles": {}, "log": [], "notices": [],
                                     "asks": {}, "home": {"pc": now}, "hold": None, "copy": {}, "report": {"at": now}, "lookouts": [], "brakes": [], **(raw if isinstance(raw, dict) else {})}
        self.doctor = model.Doctor(lambda url, timeout: self.s.serving.get(url, timeout), asker=asker, sleep=sleep)
        self.phone = Phone(self._faustus, send=sender)
        self.copies = Copies(services.cluster, looks=lambda: self.looks, clock=clock, sleep=sleep,
                             options=lambda: {"to": self.opt("copy_to"), "keep": self.opt("copy_keep"), "skip": self.opt("copy_skip")})

    # ------------------------------------------------------------------ lifecycle
    def opt(self, key: str) -> Any:
        return self.s.settings["house_" + key]

    def lang(self) -> str:
        return self.opt("lang")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="prometheus-house", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        self._stop.wait(8.0)                                     # the first round of probes
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - whoever watches must not fall
                log.exception("house")
            self._wake.wait(TICK_S)
            self._wake.clear()

    def close(self) -> None:
        was = self._thread is not None and self._thread.is_alive()
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=3)
        if was:                                                  # an update or a move: the lookouts give it time
            self._pulse(self.clock(), hold=self.clock() + 1200, wait=3.0)
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._save()

    def _save(self) -> None:
        with self._lock:
            try:
                write_json_atomic(self.path, self.data)
            except (OSError, RuntimeError) as exc:               # a dict that changed size meanwhile: the next round saves it
                log.warning("house: could not save: %s", exc)

    def tick(self) -> None:
        if not self.opt("watch"):
            return
        now = self.clock()
        for step in (self._presence, self._look, self._sparks, self._judge, self._heat, self._pc, self._model, self._nightly, self._report, self._pulse, self._deliver, self._diary):
            try:
                step(now)
            except Exception:  # noqa: BLE001 - one part that breaks must not stop the others
                log.exception("house: %s", step.__name__)
        self._save()

    # ------------------------------------------------------------------ who is around
    def held(self, now: Optional[float] = None) -> bool:
        hold = self.data.get("hold")
        return bool(hold and hold["until"] > (now or self.clock()))

    def hold(self, minutes: float, why: str = "") -> dict[str, Any]:
        """Somebody is working on the machines: nothing is repaired nor told for a while. 0 ends it."""
        self.data["hold"] = {"until": self.clock() + 60 * minutes, "why": why[:200]} if minutes > 0 else None
        self._pulse_far = 0.0
        self._pulse(self.clock())
        self._save()
        return {"hold": self.data["hold"]}

    def _presence(self, now: float) -> None:
        if not self.on_trip() and self.hub is not None and self.hub.hub_available():
            self.data["home"]["pc"] = now

    def on_trip(self) -> bool:
        return any((x.get("trip") or {}).get("hub") == "node" and (x.get("trip") or {}).get("phase") == "active" for x in self.looks.values())

    def away(self) -> bool:
        mode = self.opt("mode")
        return mode == "away" or (mode == "auto" and (self.on_trip() or self.clock() - self.data["home"]["pc"] > AWAY_S))

    def nodes(self) -> list[Any]:
        return self.s.cluster.enabled()

    def name(self, node_id: str) -> str:
        node = self.s.cluster.nodes.get(node_id)
        return node.conf["name"] if node else node_id

    def here(self) -> Optional[str]:
        """The Spark this app runs on, or None on a PC."""
        return next((n.id for n in self.nodes() if self.host in ((n.metrics or {}).get("hostname"), (self.looks.get(n.id) or {}).get("host"))), None)

    def helper(self, node_id: str, op: str, timeout: float = 60.0, **args: Any) -> dict[str, Any]:
        return run_script(self.s.cluster.node(node_id).transport, "house", {"op": op, **args}, timeout=timeout)

    def _faustus(self) -> Optional[tuple[Any, str]]:
        """Where Faustus keeps the phone's subscription."""
        return next(((self.s.cluster.node(node_id), s["folder"]) for node_id, look in self.looks.items() for s in look.get("services") or [] if s["id"] == "faustus" and s.get("folder")), None)

    # ------------------------------------------------------------------ the diary
    def write(self, kind: str, key: str, name: str, at: float, **more: Any) -> dict[str, Any]:
        """``minor`` rows are in the diary and not in the line of the day; ``quiet`` ones are only kept to reason with."""
        row = {"id": uuid.uuid4().hex[:10], "kind": kind, "key": key, "name": name, "t": at, "ended": None, **more}
        with self._lock:
            self.data["log"].insert(0, row)
            del self.data["log"][KEEP_LOG:]
        return row

    def _diary(self, now: float) -> None:
        """What happened goes to the Hub when there is one, also what happened while it was off: whoever keeps the incidents of the family reads it from there. Once when a
        person is needed and once when it is over."""
        if self.hub is None or not self.hub.hub_available():
            return
        place = "node" if self.on_trip() else "pc"               # two Hubs, two buses: each hears all of it
        for row in reversed(list(self.data["log"])):
            trouble = next((x for x in self.data["troubles"].values() if x.get("row") == row["id"]), {})
            note = next((n for n in self.data["notices"] if n["id"] == trouble.get("notice") and not n.get("closed")), None)
            stage = "ended" if row.get("ended") else "needs" if note else ""
            if row.get("quiet") or row.get("minor") or not stage or (row.get("heard") or {}).get(place) == stage:
                continue
            words = happened(row, row["t"]) if stage == "ended" else note["title"]
            where, _, thing = row["key"].partition(":")                # app:<spark>/<app>
            if not self.s.emit("house.happened", {"id": row["id"], "kind": row["kind"], "app": thing.partition("/")[2] if where == "app" else "", "name": row["name"], "t": row["t"], "ended": row["ended"], "tries": row.get("tries", trouble.get("tries", 0)),
                                                  "es": words["es"], "en": words["en"], "detail": row.get("detail") or "", "url": self.url(note)}, wait=True):
                return
            row["heard"] = {**(row.get("heard") or {}), place: stage}

    # ------------------------------------------------------------------ one trouble, from the first sign to the last
    def observe(self, key: str, bad: Optional[bool], now: float, *, kind: str, name: str = "", detail: str = "", confirm: int = 2, after_s: float = 0.0, repair: Optional[Callable[[], Any]] = None,
                waits: tuple[float, ...] = WAITS, settle_s: float = 180.0, tell: Optional[Callable[[dict[str, Any]], Optional[dict[str, Any]]]] = None, tell_after_s: float = 0.0, good: int = 2,
                quiet: bool = False, **facts: Any) -> None:
        """One reading of one thing. ``bad`` None says nothing either way. Bad ``confirm`` times and for ``after_s`` seconds, it is a trouble: ``repair`` runs once per
        entry of ``waits`` (seconds since the try before), and when they are spent and ``settle_s`` has gone by (or at once with no repair), ``tell`` writes the notice."""
        troubles = self.data["troubles"]
        tr = troubles.get(key)
        if bad is None:
            return
        if not bad:
            if tr:
                tr["good"] = tr.get("good", 0) + 1
                if not tr.get("open"):
                    troubles.pop(key, None)
                elif tr["good"] >= good:
                    self._over(key, now)
            return
        if tr is None:
            tr = troubles[key] = {"kind": kind, "name": name, "since": now, "count": 0, "tries": 0, "next": 0.0}
        tr.update(count=tr["count"] + 1, good=0, detail=detail[:300], **facts)
        if tr["count"] < confirm or now - tr["since"] < after_s or self.held(now):
            return
        if not tr.get("open"):
            tr["open"] = True
            if not quiet:
                tr["row"] = self.write(kind, key, name, tr["since"], detail=detail[:300], **facts)["id"]
        if key in self._busy:
            return
        if repair and tr["tries"] < len(waits):
            tr["next"] = tr["next"] or tr["since"] + waits[0]
            if now >= tr["next"]:
                tr["tries"] += 1
                tr["next"] = now + (waits[tr["tries"]] if tr["tries"] < len(waits) else settle_s)
                self._mend(key, repair, tr)
            return
        if tell and now >= tr["next"] and now - tr["since"] >= tell_after_s and not tr.get("notice"):
            words = tell(tr)
            if words:
                tr["notice"] = self.notice(key, kind, now, **words)["id"]

    def _mend(self, key: str, repair: Callable[[], Any], tr: dict[str, Any]) -> None:
        def work() -> None:
            try:
                res = repair()
                tr["result"] = "" if not isinstance(res, dict) or res.get("ok", True) else str(res.get("error") or "failed")[:300]
                if isinstance(res, dict) and res.get("again"):       # it was not the moment: that try does not count
                    tr.update(tries=max(0, tr["tries"] - 1), next=self.clock() + float(res["again"]))
            except Exception as exc:  # noqa: BLE001 - the next try, or the person, is told why
                tr["result"] = getattr(exc, "message", "") or f"{type(exc).__name__}: {exc}"[:300]
                log.warning("house: %s: %s", key, tr["result"])
            finally:
                self._busy.pop(key, None)
                self._looked.clear()
                self._wake.set()

        self._busy[key] = {"since": self.clock()}
        threading.Thread(target=work, name=f"house-{key}", daemon=True).start()

    def forget(self, key: str) -> None:
        """It is no longer something to watch: moved, switched off or unloaded on purpose."""
        tr = self.data["troubles"].pop(key, None)
        if tr:
            note = next((n for n in self.data["notices"] if n["id"] == tr.get("notice")), None)
            if note and not note.get("closed"):
                note["closed"] = self.clock()

    def _over(self, key: str, now: float) -> None:
        tr = self.data["troubles"].pop(key, None) or {}
        row = next((h for h in self.data["log"] if h["id"] == tr.get("row")), None)
        if row:
            row.update(ended=now, tries=tr.get("tries", 0), **{k: tr[k] for k in ("how", "peak", "freed") if tr.get(k)})
        note = next((n for n in self.data["notices"] if n["id"] == tr.get("notice")), None)
        if note and not note.get("closed"):
            self.close_notice(note, now, row)

    # ------------------------------------------------------------------ notices: only what needs a person
    def notice(self, key: str, kind: str, now: float, *, title: Text, body: Text, actions: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
        note = next((n for n in self.data["notices"] if n["key"] == key and not n.get("closed")), None)
        if note:
            note.update(title=title, body=body, actions=actions or [])
            return note
        note = {"id": uuid.uuid4().hex[:10], "key": key, "kind": kind, "t": now, "title": title, "body": body, "actions": actions or [], "told": None, "closed": None}
        self.data["notices"].insert(0, note)
        del self.data["notices"][KEEP_NOTICES:]
        self.s.emit("house.notice", {"id": note["id"], "kind": kind, "title": title["es"], "body": body["es"]})
        return note

    def close_notice(self, note: dict[str, Any], now: float, row: Optional[dict[str, Any]] = None) -> None:
        note["closed"] = now
        if note.get("told"):                                     # the one on the phone changes in silence
            text = pick(happened(row, now), self.lang()) if row else pick(note["title"], self.lang())
            self.phone.send(pick(t("Arreglado", "Solved"), self.lang()), text, self.url(note), key=note["id"], urgency="normal")

    def base(self) -> str:
        """The address of this app from outside: the private one when there is one."""
        base = ""
        for look in self.looks.values():
            for d in (look.get("door") or {}).get("doors") or []:
                if str(d.get("to", "")).rstrip("/").endswith(f":{self.s.config.port}"):
                    base = f"https://{d['host']}" + ("" if d["port"] == 443 else f":{d['port']}")
        return base or str(self.s.settings["router_public_url"] or "").rstrip("/") or f"http://127.0.0.1:{self.s.config.port}"

    def url(self, note: Optional[dict[str, Any]] = None, act: str = "") -> str:
        """The address of the page from outside."""
        return self.base() + "/vigilancia" + (f"?aviso={note['id']}" + (f"&hacer={act}" if act else "") if note else "")

    def _deliver(self, now: float) -> None:
        if self.held(now):
            return
        for note in [n for n in self.data["notices"] if not n.get("closed") and not n.get("told")]:
            if now < note.get("retry", 0):
                continue
            title, body, heard = pick(note["title"], self.lang()), pick(note["body"], self.lang()), False
            # The Hub lives on that PC: about it, it is the phone that has to know, whoever is at home.
            if self.hub is not None and not self.on_trip() and note["kind"] != "pc":
                res = self.hub.notify(title, body, priority="high", url=self.url(note), group="house", dedupe_key=f"house:{note['id']}")
                heard = bool(res.get("ok") and res.get("delivered") and not self.away())
                note["way"] = "hub" if heard else ""
            if not heard:
                buttons = [{"action": a["id"], "title": pick(a["label"], self.lang()), "url": a.get("url") or self.url(note, a["id"])} for a in note["actions"]]
                res = self.phone.send(title, body, self.url(note), key=note["id"], actions=buttons)
                heard = bool(res["ok"])
                note["way"] = "phone" if heard else "offline" if res.get("offline") else "none"
            if heard:
                note["told"] = now
            else:
                note["retry"] = now + (60 if note["way"] == "offline" else 900)

    # ------------------------------------------------------------------ what a person can press
    def act(self, notice_id: str, action: str) -> dict[str, Any]:
        note = next((n for n in self.data["notices"] if n["id"] == notice_id), None)
        if not note:
            raise SparkError("not_found", "That notice is no longer there.")
        if note.get("closed"):
            return {"ok": True, "already": True, "notice": self.note_view(note)}
        tr = next((x for x in self.data["troubles"].values() if x.get("notice") == note["id"]), None)
        if action == "done":
            note["closed"] = self.clock()
            self._save()
            return {"ok": True, "notice": self.note_view(note)}
        a = next((x for x in note["actions"] if x["id"] == action and x.get("do")), None)
        if not a:
            raise SparkError("invalid", f"That notice has no action {action!r}.", hint="One of: " + ", ".join(x["id"] for x in note["actions"]))
        if (note.get("doing") or {}).get("state") == "running":
            return {"ok": True, "already": True, "notice": self.note_view(note)}
        note["doing"] = {"action": action, "state": "running", "since": self.clock()}

        def work() -> None:
            try:
                res = self.do(a["do"], **a["args"])
                if isinstance(res, dict) and res.get("id") and res.get("kind"):       # a job: follow it to its end
                    while (job := self.s.jobs.get(res["id"]))["state"] == "running":
                        note["doing"]["line"] = ((job.get("log") or "").splitlines() or [""])[-1]
                        self.sleep(1.0)
                    if job["state"] != "done":
                        raise SparkError("remote_failed", ((job.get("log") or "").splitlines() or [job["state"]])[-1])
                note["doing"].update(state="done", ended=self.clock())
                if tr:                                           # watched again from here: if it comes back there will be another notice
                    tr.update(tries=0, next=self.clock() + 300, notice=None)
                note["closed"] = self.clock()
            except Exception as exc:  # noqa: BLE001 - the page shows it
                note["doing"].update(state="failed", ended=self.clock(), error=getattr(exc, "message", "") or str(exc)[:300])
            finally:
                self._looked.clear()
                self._wake.set()
                self._save()

        threading.Thread(target=work, name=f"house-act-{a['do']}", daemon=True).start()
        return {"ok": True, "notice": self.note_view(note)}

    def do(self, what: str, **a: Any) -> Any:
        if what == "restart":
            res = self.helper(a["node"], "mend", what="restart", unit=a["unit"], timeout=130)
            if not res["ok"]:
                raise SparkError("remote_failed", res.get("error") or "It does not start.")
            return res
        if what == "wake":
            return [self.s.power.act(n, "wake") for n in a["nodes"]]
        if what == "reload":
            return self.reload(a.get("recipe") or (self.data.get("wanted") or {}).get("recipe") or self.s.workshop.return_recipe())
        if what == "queue":
            return self._mend_queue()
        if what == "leave":
            want, self.data["wanted"] = self.data.get("wanted"), None
            self.forget("model")
            return self.s.recipes.stop(want["recipe"], wait=True) if want else {}
        if what == "clean":
            return self.make_room(a["node"])
        if what == "copy":
            return self.copy_now()
        if what == "restore":
            return self.restore(a["app"], a.get("stamp") or "", a.get("only"))
        if what == "reboot":
            return self.s.power.act(a["node"], "restart", confirm=True)
        if what == "install":
            return self.install()
        if what == "pc":
            return self.pc_order(a["what"])
        raise SparkError("invalid", f"Unknown action {what!r}.")
