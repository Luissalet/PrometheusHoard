# prometheus:relay
"""The Hub and the apps that are on a trip (``docs/travel.md`` of the Hub), when the Spark that carries them goes off.

They live in ``~/hoard-travel``, the same place in every Spark, and ``state.json`` there says who holds them. Its own program (``bin/travel_node.py``) knows how to
go on with a copy (``adopt``) and how to step aside (``yield``); this puts under it what a Spark without a session of the user does not have: something that
answers as ``systemctl`` and as ``tailscale`` (``hands/``), over processes the post keeps up. Standard library only."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ground import HERE, Units, full, load, save  # noqa: E402

ID = "trip"
OURS = ("/hands", "/witness", "/units", "/aside", "/.relay-from")          # what each Spark has of its own in there


def folder(app):
    return os.path.join(full(app["root"]), app["data"])


def record(path):
    try:
        with open(os.path.join(path, "state.json"), encoding="utf-8") as fh:
            said = json.load(fh)
        return said if isinstance(said, dict) else {}
    except (OSError, ValueError):
        return {}


def active(path):
    r = record(path)
    return r.get("hub") == "node" and r.get("phase") == "active"


def apps(conf, where):
    """The apps with data in this Spark: at ``home``, in ``data`` (in charge here), in ``live`` (the copy) or in a copy that can go on (``ready``)."""
    trip, out, copy = conf.get("trip"), list(conf["apps"]), os.path.join(HERE, "live", ID)
    if trip and {"home": lambda: record(folder(trip)).get("hub") == "node", "data": lambda: bool(load("trip.json")), "live": lambda: os.path.isdir(copy), "ready": lambda: active(copy)}[where]():
        out.append(trip)
    return out


class Trip:
    """The same questions as ``Units`` and ``Own``, asked to the program of the trip."""

    def __init__(self, conf, own):
        self.conf, self.own, self.units, self.tries = conf, own, Units(conf), []

    def names(self, app):
        try:
            with open(os.path.join(folder(app), "node.json"), encoding="utf-8") as fh:
                base = json.load(fh).get("units") or "hoard-travel"
        except (OSError, ValueError):
            base = "hoard-travel"
        return f"{base}-hub.service", f"{base}-front.service"

    def ctl(self, *args, timeout=150):
        if not self.own:
            return self.units.ctl(*args, timeout=timeout)
        return subprocess.run([sys.executable, os.path.join(HERE, "post.py"), "unit", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)

    def node(self, app, *args, timeout=300):
        """An order to the program of the trip, and what it answers."""
        env = {**os.environ, "HOARD_TRAVEL_HOME": folder(app)}
        if self.own:
            env["PATH"] = os.path.join(folder(app), "hands") + os.pathsep + env.get("PATH", os.defpath)
        r = subprocess.run([sys.executable, os.path.join(folder(app), "bin", "travel_node.py"), *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, env=env)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            return {"ok": False, "error": (r.stderr or r.stdout).strip()[-300:] or "it says nothing"}

    def wanted(self, app):
        return active(folder(app))

    def running(self, app):
        if self.own:
            return Bench(self.conf).alive(self.names(app)[0])
        return self.ctl("is-active", self.names(app)[0]).stdout.strip() in ("active", "activating", "deactivating", "reloading")

    def start(self, app):
        note = os.path.join(folder(app), ".relay-from")
        if not self.wanted(app):
            return ""                              # the trip ended, or it is on its way back: nobody starts it from here
        try:
            with open(note, encoding="utf-8") as fh:
                dead = fh.read().strip()
        except OSError:
            hub, front = self.names(app)
            self.ctl("reset-failed", hub)
            bad = [r for r in (self.ctl("start", front), self.ctl("start", hub)) if r.returncode]
            return (bad[0].stderr.strip() or "it does not start")[-300:] if bad else ""
        said = self.node(app, "adopt", dead)
        if not said.get("ok") and not self.running(app):
            return str(said.get("error") or "it does not start")[-300:]
        with contextlib.suppress(OSError):
            os.remove(note)
        return ""

    def stop(self, app):
        for u in self.names(app):
            self.ctl("stop", u)
        return not self.running(app)

    def keep(self, app):
        if self.own and self.wanted(app) and Bench(self.conf).fallen():
            self.ctl("keep")


class Hands:
    """Each app with who knows how to start it."""

    def __init__(self, core, trip):
        self.core, self.trip = core, trip

    def _of(self, app):
        return self.trip if app["id"] == ID else self.core

    def __getattr__(self, name):
        return lambda app, *a, **k: getattr(self._of(app), name)(app, *a, **k)


# ============================================================================================ what answers as systemctl where there is none
def lay_hands(path, address):
    """``hands/`` of a trip folder. ``address``: the program of the private network and its socket, or None."""
    hands = os.path.join(path, "hands")
    os.makedirs(hands, mode=0o700, exist_ok=True)
    texts = {"systemctl": f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(os.path.join(HERE, 'post.py'))} unit \"$@\"\n",
             "tailscale": f"#!/bin/sh\nexec {shlex.quote(address[0])} --socket={shlex.quote(address[1])} \"$@\"\n" if address else None}
    for name, text in texts.items():
        to = os.path.join(hands, name)
        if text is None:
            with contextlib.suppress(OSError):
                os.remove(to)
            continue
        with open(to + ".new", "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(to + ".new", 0o700)
        os.replace(to + ".new", to)


def read_unit(path):
    out = {"env": {}, "cwd": None, "cond": None, "cmd": None}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            key, sep, value = line.strip().partition("=")
            if not sep:
                continue
            if key == "WorkingDirectory":
                out["cwd"] = value
            elif key == "ExecCondition":
                out["cond"] = shlex.split(value)
            elif key == "ExecStart":
                out["cmd"] = shlex.split(value)
            elif key == "Environment":
                for pair in shlex.split(value):
                    k, _, v = pair.partition("=")
                    out["env"][k] = v
    return out


def born(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
            rest = fh.read().rpartition(")")[2].split()
        return None if rest[0] == "Z" else int(rest[19])
    except (OSError, IndexError, ValueError):
        return None


class Bench:
    """A few services as plain processes: what each has to be is in ``units.json``, and each turn of the post brings back what fell."""

    def __init__(self, conf):
        self.conf = conf
        self.home = folder(conf["trip"])

    def rows(self):
        return load("units.json", {}) or {}

    def write(self, name, **values):
        rows = self.rows()
        rows[name] = {**rows.get(name, {}), **values}
        save("units.json", rows)

    def alive(self, name):
        row = self.rows().get(name) or {}
        return bool(row.get("pid")) and born(row["pid"]) == row.get("born")

    def spec(self, name):
        for where in (os.path.join(self.home, "units"), os.path.expanduser("~/.config/systemd/user")):
            if os.path.isfile(os.path.join(where, name)):
                return read_unit(os.path.join(where, name))
        return None

    def family(self, name):
        """What the service left running: its session, what they started, and for the Hub whatever works inside the apps of the trip."""
        row, me, out, parents = self.rows().get(name) or {}, set(), set(), {}
        pid = os.getpid()
        while pid > 1:                             # never whoever is asking
            me.add(pid)
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                    pid = int(fh.read().rpartition(")")[2].split()[1])
            except (OSError, ValueError, IndexError):
                break
        first = row.get("pid") if self.alive(name) else None
        inside = [os.path.realpath(os.path.join(self.home, x)) for x in ("hub", "apps")] if name.endswith("-hub.service") else []
        for p in map(int, filter(str.isdigit, os.listdir("/proc"))):
            with contextlib.suppress(OSError, ValueError, IndexError):
                with open(f"/proc/{p}/stat", encoding="utf-8", errors="replace") as fh:
                    rest = fh.read().rpartition(")")[2].split()
                if os.stat(f"/proc/{p}").st_uid != os.getuid() or rest[0] == "Z":
                    continue
                parents[p] = int(rest[1])
                if row.get("pid") and int(rest[3]) == row["pid"]:
                    out.add(p)
                where = os.readlink(f"/proc/{p}/cwd")
                if any(where == x or where.startswith(x + os.sep) for x in inside):
                    out.add(p)
        if first:
            out.add(first)
        while more := {p for p, up in parents.items() if up in out and p not in out}:
            out |= more
        return out - me

    def start(self, name):
        if self.alive(name):
            return 0
        spec = self.spec(name)
        if not spec or not spec["cmd"]:
            print(f"Unit {name} not found.", file=sys.stderr)
            return 5
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HOARD_", "FAUSTUS_", "HERMES_", "VIRTUAL_ENV", "PYTHON"))}
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", os.defpath).split(os.pathsep) if not p.endswith("/hands")) or os.defpath
        env.update(spec["env"])
        if spec["cond"] and subprocess.run(spec["cond"], env=env, cwd=spec["cwd"], stdin=subprocess.DEVNULL, capture_output=True, timeout=120).returncode:
            self.write(name, want=False, pid=0)
            return 0                               # as systemd: a condition that does not hold is not a failure
        self.sweep(name)
        logs = os.path.join(HERE, "logs")
        os.makedirs(logs, exist_ok=True)
        path = os.path.join(logs, name.removesuffix(".service") + ".log")
        with contextlib.suppress(OSError):
            os.replace(path, path + ".1")
        with open(path, "ab") as log:
            p = subprocess.Popen(spec["cmd"], cwd=spec["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        with contextlib.suppress(OSError):
            with open(f"/proc/{p.pid}/oom_score_adj", "w", encoding="ascii") as fh:
                fh.write("800")
        self.write(name, want=True, pid=p.pid, born=born(p.pid), at=time.time())
        return 0

    def sweep(self, name, grace=40.0):
        end = time.monotonic() + grace
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for pid in self.family(name):
                with contextlib.suppress(OSError):
                    os.kill(pid, sig)
            while self.family(name) and time.monotonic() < end:
                time.sleep(0.2)
            end = time.monotonic() + 10
        return not self.family(name)

    def stop(self, name):
        self.write(name, want=False)
        ok = self.sweep(name)
        self.write(name, pid=0)
        return 0 if ok else 1

    def fallen(self):
        """What should be up and is not, once its wait is over: longer each time it falls."""
        out = []
        for name, row in self.rows().items():
            tries = [t for t in row.get("tries") or [] if time.time() - t < 3600]
            if row.get("want") and not self.alive(name) and not (tries and time.time() - tries[-1] < min(600, 10 * 2 ** len(tries))):
                out.append((name, tries))
        return out

    def keep(self):
        for name, tries in self.fallen():
            self.write(name, tries=[*tries, time.time()])
            self.start(name)

    def main(self, argv):
        what = [a for a in argv if not a.startswith("-")]
        verb, names = (what[0] if what else ""), what[1:]
        if verb in ("daemon-reload", "enable", "disable", "reset-failed"):
            return 0
        if verb == "keep":
            self.keep()
            return 0
        if verb == "is-active":
            up = self.alive(names[0])
            print("active" if up else "inactive")
            return 0 if up else 3
        if verb == "show":
            print("0")
            return 0
        if verb in ("start", "stop", "restart"):
            bad = 0
            for n in names:
                bad = (verb != "start" and self.stop(n)) or (verb != "stop" and self.start(n)) or bad
            return bad
        print(f"unknown: {verb}", file=sys.stderr)
        return 1


# ============================================================================================ leaving the folder ready
def ready_to_adopt(app, dead, *, address=None, was="", now=""):
    """After the copy became the data: the folder speaks of this Spark. ``was``/``now``: the name of each on the private network."""
    path = folder(app)
    lay_hands(path, address)
    node = os.path.join(path, "node.json")
    try:
        with open(node, encoding="utf-8") as fh:
            said = json.load(fh)
    except (OSError, ValueError):
        said = {}
    with open(node + ".new", "w", encoding="utf-8") as fh:
        json.dump({**said, "serve": bool(address) and said.get("serve", True)}, fh)
    os.replace(node + ".new", node)
    if was and now:
        with contextlib.suppress(OSError):
            with open(os.path.join(path, "front.json"), encoding="utf-8") as fh:
                text = fh.read()
            with open(os.path.join(path, "front.json.new"), "w", encoding="utf-8") as fh:
                fh.write(text.replace(was, now))
            os.replace(os.path.join(path, "front.json.new"), os.path.join(path, "front.json"))
    arrived(app, dead)


def arrived(app, dead):
    with open(os.path.join(folder(app), ".relay-from"), "w", encoding="utf-8") as fh:
        fh.write(dead)


def lay_witness(app):
    """At home, the service of the Hub asks before starting whether another Spark went on (``may-run`` of its program calls it)."""
    path = folder(app)
    to = os.path.join(path, "witness")
    if os.path.isdir(path) and not os.path.exists(to):
        with open(to + ".new", "w", encoding="utf-8") as fh:
            fh.write(f"#!/bin/sh\n[ ! -f {shlex.quote(os.path.join(HERE, 'post.py'))} ] || exec /usr/bin/python3 {shlex.quote(os.path.join(HERE, 'post.py'))} may-start trip\n")
        os.chmod(to + ".new", 0o700)
        os.replace(to + ".new", to)
