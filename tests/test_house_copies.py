"""The nightly copy, for real: two folders play two Sparks, and the programs that run there are the ones that would run on them."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from prometheus_hoard.errors import SparkError
from prometheus_hoard.house.copies import Copies
from prometheus_hoard.transport import RunResult

pytestmark = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="what it runs is made for the Sparks")


class LocalTransport:
    """A home folder of this machine as if it were a Spark."""

    def __init__(self, home):
        self.home, self.cut = Path(home), 0
        self.env = {**os.environ, "HOME": str(home), "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"}

    def run(self, command, *, timeout=30.0, stdin=None):
        r = subprocess.run(["bash", "-c", command], input=stdin, capture_output=True, text=True, env=self.env, timeout=timeout)
        return RunResult(r.returncode, r.stdout, r.stderr)

    def pipe_to(self, command, other, into, *, seen=None):
        a = subprocess.Popen(["bash", "-c", command], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=self.env)
        data = a.communicate()[0]
        if self.cut and " \"op\": \"send\"" in command.replace("{\"op\"", " \"op\""):
            data, self.cut = data[: self.cut], 0
        b = subprocess.run(["bash", "-c", into], input=data, capture_output=True, env=other.env)
        if a.returncode or b.returncode:
            raise SparkError("remote_failed", f"exit codes {(a.returncode, b.returncode)}: {b.stdout.decode()[-200:]}")
        return len(data)


class Node:
    def __init__(self, id, home):
        self.id, self.conf, self.transport, self.online = id, {"name": id.capitalize()}, LocalTransport(home), True
        self.metrics = {"disks": [{"free": 10**12}]}


class Cluster:
    def __init__(self, *nodes):
        self.nodes = {n.id: n for n in nodes}

    def enabled(self):
        return list(self.nodes.values())

    def node(self, ref):
        return self.nodes[ref]


@pytest.fixture
def sparks(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    (a / "family/hermes/data/notes/2026/lists/logs").mkdir(parents=True)
    (a / "family/hermes/data/logs").mkdir()
    b.mkdir()
    data = a / "family/hermes/data"
    db = sqlite3.connect(data / "app.db", check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT)")
    db.executemany("INSERT INTO messages (body) VALUES (?)", [(os.urandom(900).hex(),) for _ in range(6000)])
    db.commit()
    (data / "settings.json").write_text('{"a": 1}')
    (data / "notes/2026/lists/logs/diary.md").write_text("una nota")
    (data / "logs/server.log").write_text("ruido")
    (data / "big.bin").write_bytes(os.urandom(5_000_000))
    (data / "link").symlink_to("settings.json")
    nodes = Node("spark3", a), Node("spark2", b)
    looks = {"spark3": {"services": [{"id": "hermes", "title": "Hermes's Hoard", "folder": str(a / "family/hermes"), "enabled": "enabled", "port": 5221}]}}
    copies = Copies(Cluster(*nodes), looks=lambda: looks, options=lambda: {"to": "", "keep": 2, "skip": []}, sleep=lambda s: None)
    yield copies, data, db, nodes
    db.close()


def rows(path):
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    finally:
        db.close()


def test_a_copy_with_the_app_writing_is_whole_and_the_next_one_is_small(sparks, monkeypatch):
    copies, data, db, _ = sparks
    stop = threading.Event()

    def write():
        while not stop.is_set():
            db.execute("INSERT INTO messages (body) VALUES (?)", ("x" * 300,))
            db.commit()
            time.sleep(0.003)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        stamps = iter(["20261221-0430", "20261222-0430", "20261223-0430"])
        monkeypatch.setattr("prometheus_hoard.house.copies.stamp_of", lambda t: next(stamps))
        first, second = copies.run(), copies.run()
    finally:
        stop.set()
        writer.join()
    a, b = first["apps"][0], second["apps"][0]
    assert first["ok"] and second["ok"] and first["keeper"] == "spark2" and a["proof"]["dbs"] == 1 and a["proof"]["rows"] >= 6000
    assert b["proof"]["rows"] > a["proof"]["rows"] and b["sent"] < a["sent"] / 3
    third = copies.run()
    kept = copies.listing("spark2")["copies"]
    assert third["ok"] and [c["stamp"] for c in kept] == ["20261223-0430", "20261222-0430"]


def test_bringing_it_back_and_undoing_it_when_the_app_does_not_like_it(sparks):
    copies, data, db, _ = sparks
    stamp = copies.run()["apps"][0]["stamp"]
    db.execute("DELETE FROM messages")
    db.execute("INSERT INTO messages (body) VALUES ('después')")
    db.commit()
    (data / "settings.json").write_text('{"a": 2}')
    did = []
    with pytest.raises(SparkError, match="back to how it was"):
        copies.restore("hermes", stamp, used="spark2", healthy=lambda s: False, mend=lambda s, what: did.append(what))
    assert did == ["stop", "start", "stop", "start"] and rows(data / "app.db") == 1 and json.loads((data / "settings.json").read_text())["a"] == 2
    res = copies.restore("hermes", stamp, used="spark2", only=["data/app.db"])
    assert rows(data / "app.db") == 6000 and json.loads((data / "settings.json").read_text())["a"] == 2
    assert rows(data.parent / res["aside"][0]) == 1             # with its own journal beside it
    copies.restore("hermes", stamp, used="spark2")
    assert json.loads((data / "settings.json").read_text())["a"] == 1 and (data / "link").is_symlink()
    assert (data / "notes/2026/lists/logs/diary.md").read_text() == "una nota"
    assert (data / "logs/server.log").read_text() == "ruido"    # left out of the copy on purpose, and not lost
    assert not list((data.parent.parent.parent / ".local/share/prometheus-house").glob("back-*"))


def test_a_transfer_cut_in_the_middle_leaves_no_copy_and_the_next_finishes_it(sparks):
    copies, data, db, (home, keeper) = sparks
    home.transport.cut = 3_000_000
    res = copies.run()
    assert not res["ok"] and copies.listing("spark2")["copies"] == []
    again = copies.run()
    assert again["ok"] and copies.listing("spark2")["copies"][0]["proof"]["ok"]


def test_the_proof_notices_a_damaged_piece_and_the_next_night_heals_it(sparks, monkeypatch):
    copies, data, db, (home, keeper) = sparks
    stamps = iter(["20261221-0430", "20261222-0430"])
    monkeypatch.setattr("prometheus_hoard.house.copies.stamp_of", lambda t: next(stamps))
    copies.run()
    listing = json.loads((keeper.transport.home / ".local/share/prometheus-house/copies/lists/hermes/20261221-0430.json").read_text())
    name = next(f for f in listing["files"] if f["p"] == "data/big.bin")["pieces"][0]
    piece = keeper.transport.home / f".local/share/prometheus-house/copies/pieces/{name[:2]}/{name}"
    piece.write_bytes(piece.read_bytes()[:-9] + b"estropead")
    proof = copies.keep(keeper, "prove", store="~/.local/share/prometheus-house/copies", app="hermes", stamp="20261221-0430")
    assert not proof["ok"] and proof["wrong"][0]["p"] == "data/big.bin"
    assert copies.run()["ok"]


def test_a_damaged_original_is_said_and_does_not_push_out_the_good_copy(sparks, monkeypatch):
    copies, data, db, _ = sparks
    stamps = iter([f"2026122{i}-0430" for i in range(1, 7)])
    monkeypatch.setattr("prometheus_hoard.house.copies.stamp_of", lambda t: next(stamps))
    copies.run()
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    raw = bytearray((data / "app.db").read_bytes())
    raw[4096 * 40:4096 * 60] = os.urandom(4096 * 20)
    (data / "app.db").write_bytes(raw)
    for name in ("app.db-wal", "app.db-shm"):
        (data / name).unlink(missing_ok=True)
    for _ in range(3):
        res = copies.run()
    assert res["apps"][0]["hurt"] == ["data/app.db"]
    sound = [c["stamp"] for c in copies.listing("spark2")["copies"] if not c["hurt"]]
    assert sound == ["20261221-0430"]                           # two nights are kept, and besides them the last one that was sound


@pytest.mark.skipif(subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode != 0 if shutil.which("unshare") else True, reason="needs a network of its own")
def test_the_app_starts_with_the_copy_and_cannot_reach_anything(sparks):
    copies, data, db, _ = sparks
    (data.parent / "app.py").write_text(
        "import http.server, json, os, socket, sqlite3\n"
        "try:\n    socket.create_connection(('1.1.1.1', 443), 3); out = True\nexcept OSError:\n    out = False\n"
        "n = sqlite3.connect('data/app.db').execute('SELECT COUNT(*) FROM messages').fetchone()[0]\n"
        "open('/tmp/boot-proof-%s.json' % os.environ['PROOF'], 'w').write(json.dumps({'rows': n, 'out': out, 'hub': os.environ['HOARD_HUB_URL']}))\n"
        "class H(http.server.BaseHTTPRequestHandler):\n    def do_GET(self):\n        self.send_response(200); self.end_headers(); self.wfile.write(b'{}')\n"
        "http.server.HTTPServer(('127.0.0.1', 5221), H).serve_forever()\n")
    service, proof = copies.looks()["spark3"]["services"][0], str(os.getpid())
    service.update(cmd=[sys.executable, str(data.parent / "app.py")], env={"PROOF": proof, "HOARD_HUB_URL": "http://127.0.0.1:8811"})
    stamp = copies.run()["apps"][0]["stamp"]
    source = copies.source("hermes")
    res = copies.keep(copies.cluster.node("spark2"), "boot", store="~/.local/share/prometheus-house/copies", app="hermes", stamp=stamp, cmd=source["cmd"], env=source["env"], was=source["root"], port=5221, memory=1e8, seconds=30)
    told = json.loads(Path(f"/tmp/boot-proof-{proof}.json").read_text())
    Path(f"/tmp/boot-proof-{proof}.json").unlink()
    assert res["ok"] and told == {"rows": 6000, "out": False, "hub": "http://127.0.0.1:8811"}
