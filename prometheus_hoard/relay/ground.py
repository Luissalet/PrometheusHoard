# prometheus:relay
"""What the post stands on: its folder, a look at the other machines, and the apps of this one. Standard library only."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flow  # noqa: E402

HERE = os.path.expanduser(os.environ.get("RELAY_DIR") or os.path.dirname(os.path.abspath(__file__)))


def load(name, default=None):
    try:
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save(name, value):
    flow.save(os.path.join(HERE, name), value)


def full(path):
    return os.path.expanduser(path)


def clock(t):
    return time.strftime("%H:%M", time.localtime(t))


def boot_id():
    if os.environ.get("RELAY_BOOT"):
        return os.environ["RELAY_BOOT"]
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def uptime():
    with open("/proc/uptime", encoding="ascii") as fh:
        return float(fh.read().split()[0])


def room():
    """Bytes of memory that can still be used."""
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            return next(int(ln.split()[1]) * 1024 for ln in fh if ln.startswith("MemAvailable"))
    except (OSError, StopIteration, ValueError):
        return 1 << 60


# ============================================================================================ looking at the others
def split(host, port):
    name, _, own = host.partition(":")
    return name, int(own or port)


def ask(host, port, timeout=2.5):
    """What another post says of itself, or None."""
    host, port = split(host, port)
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", "/")
        said = json.loads(conn.getresponse().read(200_000))
        return said if isinstance(said, dict) and isinstance(said.get("term"), dict) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def knock(host, port, timeout=2.5, refusal=True):
    """Whether there is a machine on at that address, even if nothing of ours answers. A refusal is an answer."""
    host, port = split(host, port)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except ConnectionRefusedError:
        return refusal
    except OSError:
        return False


def ping(host):
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        return subprocess.run(["ping", "-c1", "-W1", split(host, 0)[0]], stdin=subprocess.DEVNULL, capture_output=True, timeout=4).returncode == 0
    return False


def way_out(hosts=("1.1.1.1:443", "8.8.8.8:443", "9.9.9.9:443")):
    return any(knock(h, 443, 3.0) for h in hosts)


# ============================================================================================ the apps on this machine
class Units:
    """At home they are services of the user."""

    def __init__(self, conf):
        self.conf = conf

    def ctl(self, *args, timeout=90):
        env = {**os.environ, "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"}
        try:
            return subprocess.run(["systemctl", "--user", *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return subprocess.CompletedProcess(args, 1, "", str(exc))

    def wanted(self, app):
        return self.ctl("is-enabled", app["unit"]).stdout.strip().startswith("enabled")

    def running(self, app):
        return self.ctl("is-active", app["unit"]).stdout.strip() in ("active", "activating", "deactivating", "reloading")

    def start(self, app):
        self.ctl("reset-failed", app["unit"])
        r = self.ctl("start", app["unit"])
        return "" if r.returncode == 0 else (r.stderr.strip() or "it does not start")[-300:]

    def stop(self, app):
        self.ctl("stop", app["unit"])
        return not self.running(app)

    def keep(self, app):
        """systemd does it."""


class Own:
    """On a Spark that carries on they are processes of the post: that machine may have no session of the user to hold services."""

    def __init__(self, conf):
        self.conf = conf
        self.tries: dict[str, list[float]] = {}

    def mine(self, app):
        """Every process that works inside the folder of the app: what it started stays there even if it left its group."""
        root, out = os.path.realpath(full(app["root"])), []
        for pid in filter(str.isdigit, os.listdir("/proc")):
            with contextlib.suppress(OSError):
                where = os.readlink(f"/proc/{pid}/cwd")
                if (where == root or where.startswith(root + os.sep)) and os.stat(f"/proc/{pid}").st_uid == os.getuid() and int(pid) != os.getpid():
                    out.append(int(pid))
        return out

    def wanted(self, app):
        return not os.path.exists(os.path.join(HERE, "unwanted"))

    def running(self, app):
        pid = (load("pids.json", {}) or {}).get(app["id"])
        return bool(pid) and pid in self.mine(app)

    def start(self, app):
        if self.mine(app):
            return "something is already running in its folder"
        if not free(app["port"]):
            return f"port {app['port']} is taken"
        logs = os.path.join(HERE, "logs")
        os.makedirs(logs, exist_ok=True)
        path = os.path.join(logs, app["id"] + ".log")
        with contextlib.suppress(OSError):
            os.replace(path, path + ".1")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HOARD_", "FAUSTUS_", "HERMES_", "RELAY_", "VIRTUAL_ENV", "PYTHON"))}
        env.update({k: full(v) if v.startswith("~") else v for k, v in (app.get("env") or {}).items()})
        with open(path, "ab") as log:
            p = subprocess.Popen([full(x) for x in app["cmd"]], cwd=full(app.get("cwd") or app["root"]), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        with contextlib.suppress(OSError):
            with open(f"/proc/{p.pid}/oom_score_adj", "w", encoding="ascii") as fh:
                fh.write("800")
        threading.Thread(target=p.wait, daemon=True).start()
        save("pids.json", {**(load("pids.json", {}) or {}), app["id"]: p.pid})
        return ""

    def stop(self, app, grace=30.0):
        end = time.monotonic() + grace
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for pid in self.mine(app):
                with contextlib.suppress(OSError):
                    os.kill(pid, sig)
            while self.mine(app) and time.monotonic() < end:
                time.sleep(0.2)
            end = time.monotonic() + 10
        pids = load("pids.json", {}) or {}
        pids.pop(app["id"], None)
        save("pids.json", pids)
        return not self.mine(app)

    def keep(self, app):
        """Start it again if it died, waiting longer each time."""
        if self.running(app):
            return
        rows = self.tries.setdefault(app["id"], [])
        rows[:] = [t for t in rows if time.monotonic() - t < 3600]
        if not rows or time.monotonic() - rows[-1] > min(600, 10 * 2 ** len(rows)):
            rows.append(time.monotonic())
            for pid in self.mine(app):
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGTERM)
            time.sleep(1)
            self.start(app)


def free(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return False
    except OSError:
        return True


def healthy(app, timeout=6.0):
    conn = http.client.HTTPConnection("127.0.0.1", app["port"], timeout=timeout)
    try:
        conn.request("GET", app.get("health") or "/api/health")
        return conn.getresponse().status < 500
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def talking(app, path, timeout=2.0):
    """The answers an app is writing now, as it says itself (``running``); False when it does not say."""
    conn = http.client.HTTPConnection("127.0.0.1", app["port"], timeout=timeout)
    try:
        conn.request("GET", path)
        return bool(json.loads(conn.getresponse().read()).get("running"))
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def sound(path):
    db = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=30)
    try:
        said = db.execute("PRAGMA quick_check(3)").fetchall()
        return "" if said == [("ok",)] else "; ".join(str(r[0]) for r in said)[:200]
    except sqlite3.DatabaseError as exc:
        return str(exc)[:200]
    finally:
        db.close()
