"""Four Sparks in one machine: a post each, apps that never stop writing, and every way of going off. The processes are the real ones; only SSH is a shell."""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

if os.name == "nt":
    pytest.skip("the post runs on the Sparks: sh, signals and systemd", allow_module_level=True)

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
# The program of a trip folder, as the Hub's own (docs/travel.md there) answers from outside: adopt, yield, may-run and serve, over systemctl.
NODE = textwrap.dedent('''
    import http.server, json, os, pathlib, subprocess, sys, time
    HOME = pathlib.Path(os.environ["HOARD_TRAVEL_HOME"]); STATE = HOME / "state.json"
    def read(): return json.loads(STATE.read_text())
    def ctl(*a): return subprocess.run(["systemctl", "--user", *a], capture_output=True, text=True)
    what = sys.argv[1]
    if what == "may-run":
        d = read()
        if d["hub"] != "node" or d["phase"] != "active": sys.exit(1)
        w = HOME / "witness"
        sys.exit(subprocess.run([str(w), str(d["epoch"])]).returncode if w.exists() else 0)
    if what == "serve":
        while True: time.sleep(1)
    if what == "adopt":
        d = read(); assert d["hub"] == "node"
        STATE.write_text(json.dumps({**d, "epoch": d["epoch"] + 1000, "phase": "active", "adopted": sys.argv[2]}))
        me = f"{sys.executable} {HOME}/bin/travel_node.py"
        (HOME / "units").mkdir(exist_ok=True)
        (HOME / "units" / "t-front.service").write_text(f"[Service]\\nWorkingDirectory={HOME}\\nExecStart={me} serve\\nEnvironment=HOARD_TRAVEL_HOME={HOME}\\n")
        (HOME / "units" / "t-hub.service").write_text(f"[Service]\\nWorkingDirectory={HOME}/hub\\nExecCondition={me} may-run\\nExecStart={sys.executable} hub.py\\nEnvironment=HOARD_TRAVEL_HOME={HOME}\\n")
        ctl("restart", "t-front.service"); r = ctl("start", "t-hub.service")
        print(json.dumps({"ok": r.returncode == 0, "error": r.stderr}))
    if what == "yield":
        d = read(); assert int(sys.argv[2]) > d["epoch"]
        STATE.write_text(json.dumps({**d, "phase": "moved", "to": sys.argv[3]}))
        ctl("stop", "t-hub.service"); ctl("stop", "t-front.service"); print(json.dumps({"ok": True}))
''')
# Its Hub: a page, and an app of the trip that it starts, writing in its own folder.
HUB = textwrap.dedent('''
    import http.server, json, os, pathlib, subprocess, sys
    HOME = pathlib.Path(os.environ["HOARD_TRAVEL_HOME"])
    subprocess.Popen([sys.executable, "app.py"], cwd=HOME / "apps" / "notes", start_new_session=True)
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            b = str(HOME).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("TRIP_PORT") or json.loads((HOME / "node.json").read_text())["hub_port"])), H).serve_forever()
''')
NOTES = textwrap.dedent('''
    import os, sqlite3, time
    d = sqlite3.connect("data/notes.db", timeout=20, isolation_level=None); d.execute("PRAGMA journal_mode=WAL"); d.execute("CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY)")
    while True:
        d.execute("INSERT INTO notes VALUES (?)", (f"{os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(os.getcwd()))))}-{time.time()}",)); time.sleep(0.05)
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
                          "env": {"WHO": n}, "vital": ["app.db"]}],
                "trip": {"id": "trip", "name": "el Hub", "name_en": "the Hub", "root": str(base / n), "data": "hoard-travel", "port": PORT + 20, "health": "/api/health", "vital": ["state.json"], "kit": [],
                         "skip": ["!state.json", "!hub/data", "!hub/extra", "!apps/*/data", "!apps/*/extra"]}}))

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


def door(h, method, path, **headers):
    """What answers at home in the port of Faustus."""
    r = urllib.request.Request(f"http://127.0.0.1:{PORT + 10}{path}", method=method, headers=headers, data=b"{}" if method != "GET" else None)
    try:
        with urllib.request.urlopen(r, timeout=5) as x:
            return x.status, x.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError:
        return 0, b""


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
    assert [x[0] for x in h.phone()] == ["B"] and "La A no contesta. Faustus siguen en la B" in h.phone()[0][1]["title"]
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


def test_home_takes_back_what_never_stops_writing_once_nobody_waits_for_an_answer(house):
    place = house.base / "A" / "relay" / "relay.json"
    place.write_text(json.dumps({**json.loads(place.read_text()), "back_s": 1.0, "quiet_s": 300, "patience_s": 6.0}))       # five minutes of silence never come
    house.down("A")
    house.until(lambda: house.writing() == ["B"] and house.view("B").get("busy") is False)
    house.up("A", "2")
    house.until(lambda: house.view("A").get("phase") == "waiting")
    house.until(lambda: house.writing() == ["A"], 60)


def test_an_app_that_says_it_is_answering_is_busy():
    sys.path.insert(0, str(RELAY))
    import http.server
    import threading

    import ground
    said = {"running": ["one"]}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            body = json.dumps(said).encode() if self.path == "/turns" else b"<html>"
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        app = {"port": server.server_address[1]}
        assert ground.talking(app, "/turns") is True and ground.talking(app, "/") is False
        said["running"] = []
        assert ground.talking(app, "/turns") is False
    finally:
        server.shutdown()
    assert ground.talking(app, "/turns") is False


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
    h.until(lambda: b"Seguir en la A" in door(h, "GET", "/", Accept="text/html")[1])
    for method, path in (("POST", "/api/session/1/message"), ("POST", "/"), ("GET", "/api/health"), ("PUT", "/api/x"), ("GET", "/static/app.js")):      # a phone that goes on with its own presses nothing
        code, body = door(h, method, path)
        assert code == 503 and b"Seguir" not in body
    time.sleep(1.5)
    assert h.writing() == [] and h.view("A")["phase"] == "asking" and "/static/relevo" in h.phone()[-1][1]["url"]
    h.up("D", "3")
    h.until(lambda: h.writing() == ["A"], 10)
    assert h.view("A")["term"]["n"] == 1
    h.down("A")                                              # alone again, and this time the person says so
    h.down("D")
    time.sleep(OFF)
    h.up("A", "4")
    h.until(lambda: door(h, "GET", "/static/relevo", Accept="text/html")[0] == 503, 20)
    assert door(h, "POST", "/static/relevo/aqui")[0] == 503
    h.until(lambda: h.writing() == ["A"], 10)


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


def test_home_cut_off_from_everybody_stops_before_the_others_start_and_stays_stopped(house):
    """It is on and writing, but it sees nobody and has no way out."""
    h, post = house, house.base / "A" / "relay" / "post.py"
    h.down("A")
    post.write_text(post.read_text().replace("out=way_out", "out=lambda: False"))
    h.up("A", "2")
    h.until(lambda: h.writing() == ["A"] and h.cmd("A", "may-start", "app") == 0)
    time.sleep(1)
    for n in "BCD":
        h.down(n)
    t0 = time.time()
    h.until(lambda: h.writing() == [], OFF * 2)
    assert OFF * 0.6 < time.time() - t0 < OFF
    end = time.time() + OFF
    while time.time() < end:
        assert h.writing() == [] and not (post.parent / "cleared.json").exists()
        time.sleep(0.1)
    assert h.view("A")["phase"] == "asking" and post.with_name("post.log").read_text().count("stepping aside") == 1
    for n in "BCD":
        h.up(n)
    h.until(lambda: h.writing() == ["A"], 20)
    assert h.view("A")["term"]["n"] == 1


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


def notes(h, n, where="hoard-travel/apps/notes/data"):
    db = sqlite3.connect(f"file:{h.base / n / where / 'notes.db'}?mode=rw", uri=True, timeout=10)
    try:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return {r[0] for r in db.execute("SELECT id FROM notes")}
    finally:
        db.close()


def hub_at(h):
    """Which Spark answers as the Hub of the trip."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT + 20}/", timeout=2) as r:
            return Path(r.read().decode()).parent.name
    except OSError:
        return ""


def test_the_hub_and_its_apps_on_a_trip_go_on_too_and_come_back(house):
    h, place = house, house.base / "A" / "hoard-travel"
    for d in ("bin", "hub/data", "apps/notes/data", "apps/notes/node_modules/x"):
        (place / d).mkdir(parents=True)
    (place / "bin" / "travel_node.py").write_text(NODE)
    (place / "hub" / "hub.py").write_text(HUB)
    (place / "apps" / "notes" / "app.py").write_text(NOTES)
    (place / "apps" / "notes" / "uv.lock").write_text("programs")
    (place / "apps" / "notes" / "node_modules" / "x" / "i.js").write_text("programs")
    (place / "node.json").write_text(json.dumps({"units": "t", "hub_port": PORT + 20}))
    (place / "front.json").write_text(json.dumps({"routes": [{"app": "hub", "public": "https://home.example:8810"}]}))
    sys.path.insert(0, str(RELAY))
    import trip
    was, trip.HERE = trip.HERE, str(h.base / "A" / "relay")
    trip.lay_hands(str(place), None)                         # this home has no services either
    trip.HERE = was
    (place / "state.json").write_text(json.dumps({"v": 1, "epoch": 0, "hub": "node", "phase": "active", "apps": {"notes": "node"}}))
    subprocess.run([sys.executable, str(place / "bin" / "travel_node.py"), "adopt", "pc"], env={**os.environ, "HOARD_TRAVEL_HOME": str(place), "RELAY_BOOT": "A1", "PATH": f"{place}/hands:{os.environ['PATH']}"}, check=True)
    h.until(lambda: hub_at(h) == "A" and (h.base / "B" / "relay" / "live" / "trip" / "apps" / "notes" / "data" / "notes.db").exists() and (h.base / "B" / "hoard-travel" / "apps" / "notes" / "uv.lock").exists())
    assert not (h.base / "B" / "hoard-travel" / "state.json").exists() and not (h.base / "B" / "relay" / "live" / "trip" / "apps" / "notes" / "uv.lock").exists()
    h.until((place / "witness").exists)
    time.sleep(1.5)
    h.down("A")
    before = notes(h, "A")
    h.until(lambda: hub_at(h) == "B" and h.writing() == ["B"], never=lambda: two(h))
    h.until(lambda: h.phone())
    assert "Faustus y el Hub siguen en la B" in h.phone()[0][1]["title"], h.phone()
    state = json.loads((h.base / "B" / "hoard-travel" / "state.json").read_text())
    assert (state["epoch"], state["phase"], state["adopted"]) == (2000, "active", "A") and len(before - notes(h, "B")) < 60
    hub = json.loads((h.base / "B" / "relay" / "units.json").read_text())["t-hub.service"]["pid"]
    os.kill(hub, signal.SIGKILL)                             # it falls there: the post brings it back
    h.until(lambda: hub_at(h) == "B" and json.loads((h.base / "B" / "relay" / "units.json").read_text())["t-hub.service"]["pid"] != hub)
    h.up("A", "2")
    h.until(lambda: json.loads((place / "state.json").read_text())["phase"] == "moved")
    time.sleep(1)
    assert h.cmd("A", "back") == {"ok": True}
    h.until(lambda: hub_at(h) == "A" and h.writing() == ["A"], 60, never=lambda: two(h))
    h.until(lambda: any("han vuelto" in x[1]["title"] for x in h.phone()))
    state, now = json.loads((place / "state.json").read_text()), notes(h, "A")
    assert (state["epoch"], state["phase"], state["adopted"]) == (3000, "active", "B")
    assert before <= now and any(x.startswith("B-") for x in now)
    assert (place / "apps" / "notes" / "uv.lock").read_text() == "programs" and (place / "apps" / "notes" / "node_modules" / "x" / "i.js").exists()
    gone = h.base / "B" / "hoard-travel"
    assert not (gone / "state.json").exists() and not (gone / "hands").exists() and (gone / "apps" / "notes" / "uv.lock").exists()
    # The person came back to the PC: from then on there is nothing of the trip to go on with.
    (place / "state.json").write_text(json.dumps({**state, "hub": "pc", "phase": "home", "epoch": 3001}))
    h.until(lambda: not any((h.base / "B" / "relay" / "live" / "trip").rglob("*.db")))
    h.down("A")
    h.until(lambda: h.writing() == ["B"], never=lambda: two(h))
    time.sleep(2)
    assert hub_at(h) == ""
