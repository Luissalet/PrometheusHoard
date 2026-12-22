"""Who watches the watcher. Cron runs this every minute on two Sparks; it needs nothing of the family to be up.

``near``, on the Spark where Prometheus lives: Prometheus leaves a sign of life every minute. When it stops, its service is restarted, waiting longer each
time; after the third try a person is told.
``far``, on another Spark: every minute it looks for that machine by all its addresses. When none answers and its own network works, the machine is off: it
tries to wake it, hands over to ``relevo`` if that program is in the same folder (whoever carries on elsewhere), and if nobody takes charge it tells the
phone by itself, because by then nothing on that machine can. It also gets the sign of life, for a machine that is on and a Prometheus that is not.

Alone with ``webpush.py`` in a folder with ``lookout.json``. Installed and refreshed by Prometheus (``house_install``); ``--remove`` takes it out of cron."""

from __future__ import annotations

import fcntl
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CRON = "# prometheus-house"
NEAR_TRIES = (480.0, 1080.0, 2400.0)      # silence in seconds before each restart
NEAR_TELL = 3600.0
OFF_S = 120.0                             # nothing answers for this long: it is off
FAR_WAKES = (120.0, 300.0, 600.0)         # and before each wake-on-LAN packet
FAR_MUTE = 900.0                          # on, but without a sign of life
FAR_TELL = 1800.0


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save(path, value):
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(value, fh)
    os.chmod(path + ".tmp", 0o600)
    os.replace(path + ".tmp", path)


def uptime():
    with open("/proc/uptime", encoding="ascii") as fh:
        return float(fh.read().split()[0])


def answers(host, port, timeout=4.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def restart(unit):
    """None when the service is not meant to run here: disabled, or moved to another machine."""
    env = {**os.environ, "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"}
    try:
        if subprocess.run(["systemctl", "--user", "is-enabled", unit], env=env, capture_output=True, text=True, timeout=20).stdout.strip() != "enabled":
            return None
        subprocess.run(["systemctl", "--user", "reset-failed", unit], env=env, capture_output=True, timeout=20)
        return subprocess.run(["systemctl", "--user", "restart", unit], env=env, capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def wake(macs):
    for mac in macs:
        packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for port in (9, 7):
                try:
                    s.sendto(packet, ("255.255.255.255", port))
                except OSError:
                    pass


def hand_over(event, facts):
    """``relevo off|back`` with the facts as JSON on stdin. True when it takes charge of telling."""
    path = os.path.join(HERE, "relevo")
    if not os.access(path, os.X_OK):
        return False
    try:
        return subprocess.run([path, event], input=json.dumps(facts), text=True, capture_output=True, timeout=50).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def push(conf, message, urgency="high"):
    sys.path.insert(0, HERE)
    import webpush
    return webpush.tell(conf.get("keys") or {}, message, urgency=urgency)


class Lookout:
    def __init__(self, conf, state, *, now=time.time, up=uptime, restart=restart, wake=wake, answers=answers, push=push, hand_over=hand_over):
        self.conf, self.state, self.now, self.up = conf, state, now, up
        self.restart, self.wake, self.answers, self.push, self.hand_over = restart, wake, answers, push, hand_over

    def say(self, es, en):
        return es if self.conf.get("lang", "es") == "es" else en

    def silence(self, pulse):
        """Seconds without a sign of life, never counting from before this machine was up nor from before it was installed."""
        last = max(float((pulse or {}).get("at") or 0), self.now() - self.up(), float(self.conf.get("since") or 0))
        return self.now() - last

    def tell(self, key, title, body):
        """Once per trouble; without internet it stays pending and goes out when there is."""
        told = self.state.get("told") or {}
        if told.get("key") == key and told.get("ok"):
            return
        res = self.push(self.conf, {"title": title, "body": body, "url": self.conf.get("url") or "/", "kind": "house", "id": "lookout"})
        self.state["told"] = {"key": key, "ok": bool(res.get("ok")), "at": self.now(), "title": title}
        self.log("told" if res.get("ok") else "could not tell", title)

    def log(self, what, more=""):
        rows = self.state.setdefault("log", [])
        rows.append({"at": round(self.now()), "what": what, **({"more": more} if more else {})})
        del rows[:-200]

    def back(self, what_es, what_en):
        gone = self.state.pop("silent_since", None)
        if gone is None:
            return
        self.log("back", f"{round(self.now() - gone)} s")
        self.state["tries"] = 0
        told = self.state.pop("told", None)
        if told and told.get("ok"):                          # the notice on the phone is replaced in silence
            self.push(self.conf, {"title": what_es if self.conf.get("lang", "es") == "es" else what_en,
                                  "body": self.say(f"Ha estado {round((self.now() - gone) / 60)} min sin contestar.", f"It was silent for {round((self.now() - gone) / 60)} min."),
                                  "url": self.conf.get("url") or "/", "kind": "house", "id": "lookout"}, urgency="normal")

    def run(self, pulse):
        if self.conf.get("role") != "near":
            return self.far(pulse)
        quiet, name = self.silence(pulse), self.conf.get("name") or "Spark"
        if (pulse and pulse.get("hold", 0) > self.now()) or quiet < NEAR_TRIES[0]:          # switched off, moved or updated on purpose
            return self.back("Prometheus ha vuelto", "Prometheus is back")
        self.state.setdefault("silent_since", self.now() - quiet)
        tries = int(self.state.get("tries") or 0)
        if tries < len(NEAR_TRIES) and quiet >= NEAR_TRIES[tries]:
            ok = self.restart(self.conf.get("unit") or "prometheus.service")
            if ok is None:
                return None
            self.state["tries"] = tries + 1
            self.log("restart", "ok" if ok else "failed")
        if quiet >= NEAR_TELL:
            self.tell("near", self.say("Prometheus no arranca", "Prometheus does not start"),
                      self.say(f"En la {name}, tras tres intentos. Faustus y lo demás siguen por su cuenta, pero nadie vigila las Sparks.",
                               f"On {name}, after three tries. Faustus and the rest carry on, but nobody is watching the Sparks."))
        return None

    def far(self, pulse):
        now, name, c = self.now(), self.conf.get("name") or "Spark", self.conf
        held = bool(pulse and pulse.get("hold", 0) > now)
        if any(self.answers(h, 22) for h in c.get("hosts") or []):
            facts = self.state.pop("off", None)
            if facts and facts.get("called"):
                self.hand_over("back", self.facts(facts))
            quiet = self.silence(pulse)
            if held or quiet < FAR_MUTE:
                return self.back(f"La {name} ha vuelto", f"{name} is back")
            self.state.setdefault("silent_since", now - quiet)
            if quiet >= FAR_TELL:
                self.tell("far-mute", self.say(f"La {name} está encendida, pero Prometheus no da señales", f"{name} is on, but Prometheus gives no sign"),
                          self.say("Se reinicia solo cada cierto tiempo; si sigue así una hora, llegará otro aviso.", "It restarts by itself now and then; if it lasts an hour another notice will come."))
            return None
        if c.get("witness") and not any(self.answers(h, 22) for h in c["witness"]):
            self.state.pop("off", None)                       # nobody answers me: the one cut off is this machine
            return None
        off = self.state.setdefault("off", {"since": now, "wakes": 0})
        gone = now - off["since"]
        if gone < OFF_S:
            return None
        self.state.setdefault("silent_since", off["since"])
        if off["wakes"] < len(FAR_WAKES) and gone >= FAR_WAKES[off["wakes"]]:
            self.wake(c.get("macs") or [])
            off["wakes"] += 1
            self.log("wake")
        if held:                                               # somebody switched it off on purpose
            return None
        off["called"] = True
        if self.hand_over("off", self.facts(off)):
            return None
        if gone >= FAR_TELL:
            at = time.strftime("%H:%M", time.localtime(off["since"]))
            self.tell("far-off", self.say(f"La {name} no responde", f"{name} does not answer"),
                      self.say(f"Desde las {at}. No se enciende por la red. Hasta que vuelva no hay Faustus ni modelo: alguien tiene que pulsar su botón.",
                               f"Since {at}. It does not wake over the network. Until it is back there is no Faustus and no model: somebody has to press its button."))
        return None

    def facts(self, off):
        return {"spark": self.conf.get("name"), "hosts": self.conf.get("hosts") or [], "off_since": off["since"], "wakes": off["wakes"], "role": "far", "order": self.conf.get("order", 1)}


def crontab(line):
    old = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout.splitlines()
    kept = [ln for ln in old if CRON not in ln]
    new = kept + ([line] if line else [])
    if new != old:
        subprocess.run(["crontab", "-"], input="\n".join(new) + "\n" if new else "", text=True, check=True)
    return new != old


def main():
    if "--install" in sys.argv:
        changed = crontab(f"* * * * * /usr/bin/python3 {HERE}/lookout.py >/dev/null 2>&1 {CRON}")
        print(json.dumps({"ok": True, "changed": changed}))
        return
    if "--remove" in sys.argv:
        print(json.dumps({"ok": True, "changed": crontab("")}))
        return
    conf = load(os.path.join(HERE, "lookout.json"))
    if not conf:
        return
    lock = open(os.path.join(HERE, "lookout.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    path = os.path.join(HERE, "lookout-state.json")
    state = load(path, {}) or {}
    state["seen"] = time.time()
    try:
        Lookout(conf, state).run(load(os.path.join(HERE, "pulse.json")))
    finally:
        save(path, state)


if __name__ == "__main__":
    main()
