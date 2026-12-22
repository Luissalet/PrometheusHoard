"""Four Sparks in one machine: a post each, apps that never stop writing, and every way of going off. The processes are the real ones; only SSH is a shell."""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import textwrap
import time
import urllib.request
from pathlib import Path

import pytest

RELAY = Path(__file__).resolve().parents[1] / "prometheus_hoard" / "relay"
PORT = int(os.environ.get("RELAY_TEST_PORT") or 30840)
OFF = 5.0

APP = textwrap.dedent('''
    import http.server, json, os, sqlite3, sys, threading, time
    port, who = int(sys.argv[1]), os.environ["WHO"]
    def db():
        d = sqlite3.connect("data/app.db", timeout=20, isolation_level=None); return d
    d = db(); d.execute("CREATE TABLE IF NOT EXISTS chat_messages (id TEXT PRIMARY KEY, who TEXT, at REAL)"); d.execute("CREATE TABLE IF NOT EXISTS n (one INTEGER PRIMARY KEY, n INTEGER)")
    d.execute("INSERT OR IGNORE INTO n VALUES (1, 0)")
    open("data/started.txt", "a").write(f"{who} {time.time()}\\n")
    def write():
        d = db()
        while True:
            t = time.time()
            d.execute("BEGIN IMMEDIATE"); d.execute("INSERT INTO chat_messages VALUES (?, ?, ?)", (f"{who}-{t}", who, t)); d.execute("UPDATE n SET n = n + 1"); d.execute("COMMIT")
            time.sleep(0.05)
    threading.Thread(target=write, daemon=True).start()
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Length", str(len(who))); self.end_headers(); self.wfile.write(who.encode())
    http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
''')
SSH = '#!/bin/sh\nhost="$1"; [ -e "%s/off-$host" ] && exit 255\n[ -e "%s/off-$RELAY_ME" ] && exit 255\nshift; exec sh -c "$(printf %%s "$*" | sed "s#%s/A/#%s/$host/#g")"\n'


class House:
    def __init__(self, base):
        self.base, self.procs = base, {}
        (base / "app.py").write_text(APP)
        ssh = base / "ssh"
        ssh.write_text(SSH % (base, base, base, base))
        ssh.chmod(0o755)
        self.nodes = {n: {"role": role, "hosts": [f"127.0.0.1:{PORT + i}"], "knock": PORT + i, "ssh": n, "place": str(base / n / "relay"), **({"order": order} if order else {})}
                      for i, (n, role, order) in enumerate((("A", "home", 0), ("B", "stand", 1), ("C", "stand", 2), ("D", "witness", 0)))}
        for i, n in enumerate(self.nodes):
            place = base / n / "relay"
            place.mkdir(parents=True)
            for f in [*RELAY.glob("*.py"), RELAY.parent / "remote" / "keep.py"]:
                (place / f.name).write_text(f.read_text())
            (base / n / "webpush.py").write_text(f"import json\ndef tell(keys, message, **k):\n    open({str(base / 'phone')!r}, 'a').write(json.dumps([{n!r}, message]) + chr(10))\n    return {{'ok': True}}\n")
            root = base / n / "app"
            (root / "data").mkdir(parents=True)
            (root / "app.py").write_text(APP) if n == "A" else None
            (place / "relay.json").write_text(json.dumps({
                "me": n, "home": "A", "nodes": self.nodes, "port": PORT + i, "listen": "127.0.0.1", "ping": False, "refusal": False, "off_s": OFF, "look_s": 0.4, "lease_s": OFF * 0.8, "back_s": 1e9, "quiet_s": 0, "rest_s": 60,
                "tick_s": 0.3, "health_s": 20, "hands": "own", "ssh": [str(ssh)], "lang": "es", "url": "https://home.example",
                "apps": [{"id": "app", "name": "Faustus", "root": str(root), "data": "data", "skip": ["cache"], "port": PORT + 10 + i, "health": "/", "cmd": [sys.executable, "app.py", str(PORT + 10 + i)],
                          "env": {"WHO": n}, "vital": ["app.db"]}]}))

    def up(self, n, boot="1"):
        (self.base / f"off-{n}").unlink(missing_ok=True)
        env = {**os.environ, "RELAY_BOOT": f"{n}{boot}", "RELAY_ME": n}
        self.procs[n] = subprocess.Popen([sys.executable, str(self.base / n / "relay" / "post.py"), "serve"], env=env, stderr=open(self.base / n / "err", "ab"), start_new_session=True)

    def down(self, n):
        """The power goes: everything of that machine at once, without a word."""
        (self.base / f"off-{n}").write_text("")
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                if str(self.base / n) + os.sep in open(f"/proc/{pid}/cmdline").read().replace("\0", " ") + os.readlink(f"/proc/{pid}/cwd") + os.sep and int(pid) != os.getpid():
                    os.kill(int(pid), signal.SIGKILL)
            except OSError:
                pass
        if n in self.procs:
            self.procs.pop(n).wait()

    def cmd(self, n, *args):
        r = subprocess.run([sys.executable, str(self.base / n / "relay" / "post.py"), *args], capture_output=True, text=True, timeout=90, env={**os.environ, "RELAY_ME": n, "RELAY_BOOT": f"{n}1"})
        return json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip().startswith("{") else r.returncode

    def view(self, n):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT + list(self.nodes).index(n)}/", timeout=3) as r:
                return json.load(r)
        except OSError:
            return {}

    def writing(self):
        """Who has an app up, asked to its port."""
        out = []
        for i, n in enumerate(self.nodes):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT + 10 + i}/", timeout=2) as r:
                    if r.read().decode() == n:
                        out.append(n)
            except OSError:
                pass
        return out

    def rows(self, n, where="data"):
        path = self.base / n / "app" / where / "app.db"
        db = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=10)
        try:
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            return [r[0] for r in db.execute("SELECT id FROM chat_messages ORDER BY at")]
        finally:
            db.close()

    def phone(self):
        return [json.loads(x) for x in (self.base / "phone").read_text().splitlines()] if (self.base / "phone").exists() else []

    def until(self, what, seconds=40.0, never=None):
        end = time.time() + seconds
        while time.time() < end:
            if what():
                return True
            if never:
                assert not never()
            time.sleep(0.1)
        logs = "\n".join(f"== {n}\n" + (self.base / n / "relay" / "post.log").read_text() + (self.base / n / "err").read_text()[-1500:] for n in self.nodes if (self.base / n / "relay" / "post.log").exists())
        raise AssertionError(f"it did not happen\n{logs}\n{json.dumps({n: self.view(n) for n in self.nodes}, indent=1)}")


@pytest.fixture
def house(tmp_path):
    h = House(tmp_path)
    for n in "ABCD":
        h.up(n)
    h.until(lambda: h.writing() == ["A"] and all((h.view(n).get("copy") or {}).get("at", 0) > time.time() - 2 and (h.base / n / "relay" / "live" / "app" / "app.db").exists() for n in "BC") and all((h.view("A").get("flows") or {}).get(n, {}).get("kit") for n in "BC"))
    yield h
    for n in "ABCD":
        h.down(n)


def two(h):
    return len(h.writing()) > 1


def test_home_goes_off_another_goes_on_and_home_brings_back_everything_even_its_last_seconds(house):
    h = house
    (h.base / "A" / "app" / "data" / "cache").mkdir()
    (h.base / "A" / "app" / "data" / "cache" / "mine").write_text("stays")
    h.down("A")
    # What A wrote after its last copy: on its disk, and nowhere else.
    db = sqlite3.connect(h.base / "A" / "app" / "data" / "app.db")
    db.execute("INSERT INTO chat_messages VALUES ('last-words', 'A', ?)", (time.time(),))
    db.commit()
    db.close()
    (h.base / "A" / "app" / "data" / "note.txt").write_text("last file")
    before = set(h.rows("A"))
    t0 = time.time()
    h.until(lambda: h.writing() == ["B"], never=lambda: two(h))
    assert time.time() - t0 >= OFF - 1
    h.until(lambda: (h.view("B").get("term") or {}).get("ready"))
    lost = before - set(h.rows("B"))
    assert "last-words" in lost and len(lost) < 40           # 20 rows a second: less than two seconds of work
    assert [x[0] for x in h.phone()] == ["B"] and "La A se ha apagado. Faustus siguen en la B" in h.phone()[0][1]["title"]
    assert h.view("C")["term"]["holder"] == h.view("D")["term"]["holder"] == "B"
    h.up("A", "2")                                           # home comes back: it does not touch anything
    time.sleep(3)
    assert h.writing() == ["B"] and h.view("A")["term"]["holder"] == "B" and h.cmd("A", "may-start", "app") == 1
    assert h.cmd("A", "back") == {"ok": True}
    h.until(lambda: h.writing() == ["A"], never=lambda: two(h))
    h.until(lambda: any("han vuelto" in x[1]["title"] for x in h.phone()))
    now = h.rows("A")
    assert before <= set(now) and any(r.startswith("B-") for r in now)
    assert (h.base / "A" / "app" / "data" / "note.txt").read_text() == "last file" and (h.base / "A" / "app" / "data" / "cache" / "mine").read_text() == "stays"
    assert "mensaje" in h.phone()[-1][1]["body"]
    h.until(lambda: all(h.view(n)["term"]["holder"] == "A" for n in "BCD") and (h.view("B").get("copy") or {}).get("at", 0) > time.time() - 2)
    assert set(now) <= set(h.rows("A")) and h.cmd("A", "may-start", "app") == 0
    h.down("A")                                              # and it can happen again
    h.until(lambda: h.writing() == ["B"], never=lambda: two(h))
    assert len(set(now) - set(h.rows("B"))) < 40


def test_two_go_off_one_after_the_other(house):
    h = house
    h.down("A")
    time.sleep(1)
    h.down("B")
    h.until(lambda: h.writing() == ["C"], never=lambda: two(h))
    h.up("B", "2")
    h.up("A", "2")
    time.sleep(4)
    assert h.writing() == ["C"] and h.view("A")["term"] == h.view("B")["term"]


def test_a_short_absence_moves_nothing_and_a_house_that_goes_dark_comes_back_as_it_was(house):
    h = house
    h.down("A")
    time.sleep(OFF * 0.4)
    h.up("A", "2")
    h.until(lambda: h.writing() == ["A"], 10, never=lambda: two(h))
    for n in "ABCD":
        h.down(n)
    time.sleep(OFF * 1.5)
    h.up("A", "3")
    time.sleep(3)
    assert h.writing() == [] and h.view("A")["phase"] == "asking"      # it cannot know yet
    h.up("D", "3")
    h.until(lambda: h.writing() == ["A"], 10)
    assert h.view("A")["term"]["n"] == 1


def test_in_doubt_nothing_moves(house):
    """B sees nobody and has no way out; D still sees home."""
    h = house
    conf = h.base / "B" / "relay" / "relay.json"
    h.down("B")
    cut = json.loads(conf.read_text())
    for n in "ACD":
        cut["nodes"][n]["hosts"], cut["nodes"][n]["knock"] = ["127.0.0.1:9"], 9
    conf.write_text(json.dumps(cut))
    (h.base / "B" / "relay" / "post.py").write_text((h.base / "B" / "relay" / "post.py").read_text().replace("out=way_out", "out=lambda: False"))
    h.up("B", "2")
    time.sleep(OFF * 2)
    assert h.writing() == ["A"] and h.view("B")["term"]["n"] == 1 and "cut off" in h.view("B")["why"]


def test_moving_on_purpose_loses_nothing_and_what_cannot_start_goes_back(house):
    h = house
    assert h.cmd("A", "move", "C")["ok"]
    h.until(lambda: h.writing() == ["C"], never=lambda: two(h))
    assert set(h.rows("A")) <= set(h.rows("C")) and h.cmd("A", "may-start", "app") == 1
    h.until(lambda: (h.view("C").get("term") or {}).get("ready"))
    assert h.cmd("A", "back") == {"ok": True}
    h.until(lambda: h.writing() == ["A"], never=lambda: two(h))
    everything = set(h.rows("A"))
    assert any(r.startswith("C-") for r in everything)
    h.until(lambda: h.view("C")["term"]["holder"] == "A" and (h.view("C").get("copy") or {}).get("at", 0) > time.time() - 2)
    h.until(lambda: any("han vuelto" in x[1]["title"] for x in h.phone()) and not h.view("A")["phase"])
    (h.base / "C" / "app" / "app.py").unlink()               # C is broken: it takes charge, cannot start and lets go
    assert h.cmd("A", "move", "C")["ok"]
    h.until(lambda: h.writing() == [], 10)
    h.until(lambda: h.writing() == ["A"], never=lambda: two(h))
    assert everything <= set(h.rows("A")) and h.view("A")["term"]["n"] == 5


def test_the_post_dies_and_comes_back_without_the_apps_noticing(house):
    h = house
    h.down("A")
    h.until(lambda: (h.view("B").get("term") or {}).get("ready"), never=lambda: two(h))
    pid = json.loads((h.base / "B" / "relay" / "pids.json").read_text())["app"]
    h.procs["B"].kill()
    h.procs["B"].wait()
    assert h.writing() == ["B"]
    h.up("B")
    time.sleep(3)
    assert json.loads((h.base / "B" / "relay" / "pids.json").read_text())["app"] == pid and h.writing() == ["B"]
    os.kill(pid, signal.SIGKILL)
    h.until(lambda: h.writing() == ["B"] and json.loads((h.base / "B" / "relay" / "pids.json").read_text())["app"] != pid, 15)


def test_apps_taken_away_on_purpose_are_not_started_from_an_old_copy(house):
    h = house
    (h.base / "A" / "relay" / "unwanted").write_text("")
    h.until(lambda: h.view("B")["term"]["holder"] == "-", 15)
    assert h.cmd("A", "may-start", "app") == 0
    h.down("A")
    time.sleep(OFF * 2)
    assert h.writing() == [] and h.view("B")["term"]["holder"] == "-"
    (h.base / "A" / "relay" / "unwanted").unlink()
    h.up("A", "2")
    h.until(lambda: h.writing() == ["A"] and h.view("B")["term"]["holder"] == "A", 20)
