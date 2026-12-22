"""The live copy against apps that never stop writing."""

import json
import os
import random
import signal
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "prometheus_hoard" / "relay"
sys.path.insert(0, str(HERE))
pytest.importorskip("fcntl", reason="windows: the relay runs on the Sparks")
import flow  # noqa: E402

WRITER = textwrap.dedent('''
    import os, random, sqlite3, sys, time
    path, mode, seed = sys.argv[1], sys.argv[2], int(sys.argv[3])
    rnd = random.Random(seed)
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.execute(f"PRAGMA journal_mode={mode}"); db.execute("PRAGMA wal_autocheckpoint=60")
    db.execute("CREATE TABLE IF NOT EXISTS rows (id INTEGER PRIMARY KEY, who TEXT, body BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS total (one INTEGER PRIMARY KEY, n INTEGER, bytes INTEGER)")
    db.execute("INSERT OR IGNORE INTO total VALUES (1, 0, 0)")
    print("ready", flush=True)
    while True:
        db.execute("BEGIN IMMEDIATE")
        for _ in range(rnd.randint(1, 12)):
            body = os.urandom(rnd.randint(10, 9000))
            db.execute("INSERT INTO rows (who, body) VALUES (?, ?)", (str(time.time()), body))
            db.execute("UPDATE total SET n = n + 1, bytes = bytes + ?", (len(body),))
        if rnd.random() < 0.3:
            old = db.execute("SELECT id, length(body) FROM rows ORDER BY random() LIMIT 1").fetchone()
            db.execute("DELETE FROM rows WHERE id = ?", (old[0],)); db.execute("UPDATE total SET n = n - 1, bytes = bytes - ?", (old[1],))
        db.execute("ROLLBACK" if rnd.random() < 0.05 else "COMMIT")
        time.sleep(rnd.random() * 0.01)
''')


def check(path):
    """The copy opens as after a power cut, is sound and keeps the promise of every transaction."""
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        n, size = db.execute("SELECT count(*), coalesce(sum(length(body)), 0) FROM rows").fetchone()
        assert (n, size) == db.execute("SELECT n, bytes FROM total").fetchone()
        return db.execute("SELECT max(id) FROM rows").fetchone()[0] or 0
    finally:
        db.close()


def copy_of(folder, to):
    """The copy is only read through a copy: opening it would finish its journal."""
    subprocess.run(["cp", "-a", str(folder), str(to)], check=True)
    return to


class Pipes:
    """Both ends in this process, joined by two pipes."""

    def __init__(self, roots, folder, **how):
        a, b = os.pipe()
        c, d = os.pipe()
        self.ends = [os.fdopen(a, "rb"), os.fdopen(b, "wb"), os.fdopen(c, "rb"), os.fdopen(d, "wb")]
        self.keeper = flow.Keeper(str(folder), sender="home", **how)
        self.error = None

        def serve():
            try:
                self.keeper.serve(self.ends[0], self.ends[3])
            except flow.Cut:
                pass
            except Exception as exc:  # noqa: BLE001
                self.error = exc
            finally:
                self.ends[3].close()
        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        self.sender = flow.Sender(flow.Source(roots), self.ends[2], self.ends[1])
        self.head = self.sender.join()

    def close(self):
        try:
            self.ends[1].close()
        except OSError:
            pass
        self.thread.join(5)


@pytest.fixture
def writers(tmp_path):
    (tmp_path / "data" / "deep").mkdir(parents=True)
    (tmp_path / "w.py").write_text(WRITER)
    procs = []

    def start(name, mode, seed=1):
        p = subprocess.Popen([sys.executable, str(tmp_path / "w.py"), str(tmp_path / "data" / name), mode, str(seed)], stdout=subprocess.PIPE, text=True)
        assert p.stdout.readline().strip() == "ready"
        procs.append(p)
        return p
    yield start
    for p in procs:
        p.kill()
        p.wait()


def test_databases_that_never_stop_are_copied_whole_and_only_what_changes_travels(tmp_path, writers):
    data = tmp_path / "data"
    writers("plain.db", "DELETE")
    writers("deep/wal.db", "WAL", 2)
    (data / "settings.json").write_text('{"a": 1}')
    (data / "cache").mkdir()
    (data / "cache" / "big").write_bytes(b"x" * 10_000_000)
    p = Pipes({"app": {"path": str(data), "skip": ["cache"]}}, tmp_path / "copy")
    last, sizes = (0, 0), []
    for turn in range(12):
        said = p.sender.batch(whole=True)
        sizes.append(said["sent"])
        seen = copy_of(tmp_path / "copy" / "live" / "app", tmp_path / f"look{turn}")
        now = (check(seen / "plain.db"), check(seen / "deep" / "wal.db"))
        assert now[0] >= last[0] and now[1] >= last[1]
        last = now
        time.sleep(0.05)
    assert min(last) > 30
    assert not (tmp_path / "copy" / "live" / "app" / "cache").exists()
    (data / "settings.json").write_text('{"a": 2}')
    (data / "new.txt").write_text("hello")
    os.remove(data / "settings.json")
    p.sender.batch(whole=True)
    live = tmp_path / "copy" / "live" / "app"
    assert (live / "new.txt").read_text() == "hello" and not (live / "settings.json").exists()
    p.close()


def test_a_wal_that_grows_does_not_read_the_whole_database_again(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    db = sqlite3.connect(data / "big.db", isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body BLOB)")
    for _ in range(40):
        db.execute("INSERT INTO t (body) VALUES (?)", (os.urandom(500_000),))
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    p = Pipes({"app": {"path": str(data)}}, tmp_path / "copy")
    assert p.sender.batch()["sent"] > 20_000_000
    db.execute("INSERT INTO t (body) VALUES (?)", (b"small",))
    p.sender.source.rest.clear()
    read = []
    real = p.sender.source._file
    p.sender.source._file = lambda name, emit, there: read.append((name, real(name, emit, there))) or read[-1][1]
    said = p.sender.batch()
    assert 0 < said["sent"] < 200_000 and read == [("app/big.db", None)]
    seen = copy_of(tmp_path / "copy" / "live" / "app", tmp_path / "look")
    assert sqlite3.connect(seen / "big.db").execute("SELECT count(*) FROM t").fetchone() == (41,)
    assert p.sender.batch()["sent"] == 0
    db.close()
    p.close()


def test_a_cut_in_the_middle_leaves_the_copy_of_before_and_joining_again_sends_only_what_is_missing(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.bin").write_bytes(os.urandom(3_000_000))
    p = Pipes({"app": {"path": str(data)}}, tmp_path / "copy")
    p.sender.batch(whole=True)
    first = (data / "a.bin").read_bytes()
    second = bytearray(first)
    second[0:100_000] = os.urandom(100_000)
    second[-10:] = b"0123456789"
    (data / "a.bin").write_bytes(second)
    out, sent = p.sender.out, 0

    class Breaks:
        def write(self, text):
            nonlocal sent
            sent += len(text)
            if sent > 90_000:
                raise BrokenPipeError()
            return out.write(text)

        def flush(self):
            out.flush()
    p.sender.out = Breaks()
    with pytest.raises(flow.Cut):
        p.sender.batch(whole=True)
    p.close()
    live = tmp_path / "copy" / "live" / "app" / "a.bin"
    assert live.read_bytes() == first
    q = Pipes({"app": {"path": str(data)}}, tmp_path / "copy")
    said = q.sender.batch(whole=True)
    assert live.read_bytes() == bytes(second) and said["sent"] <= 4 * flow.CHUNK
    q.close()


def test_a_complete_batch_is_finished_after_a_cut_while_it_was_being_put_in_place(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    for n in "abc":
        (data / n).write_bytes(n.encode() * 200_000)
    p = Pipes({"app": {"path": str(data)}}, tmp_path / "copy")
    p.sender.batch(whole=True)
    for n in "abc":
        (data / n).write_bytes(n.upper().encode() * 150_000)
    real, seen = p.keeper.path, []

    def dies(name):
        seen.append(name)
        if len(seen) > 2:
            raise OSError("cut")
        return real(name)
    p.keeper.path = dies
    with pytest.raises(flow.Cut):
        p.sender.batch(whole=True)
    p.close()
    again = flow.Keeper(str(tmp_path / "copy"), sender="home")
    assert again.settle() and not again.settle()
    assert [(tmp_path / "copy" / "live" / "app" / n).read_bytes() for n in "abc"] == [n.encode() * 150_000 for n in "ABC"]


def test_a_folder_of_small_files_is_put_in_place_with_one_flush_and_a_change_of_date_writes_nothing(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    for n in range(300):
        (data / f"{n}.txt").write_text(str(n))
    flushed, whole = [], []
    real, everything = os.fsync, os.sync
    monkeypatch.setattr(flow.os, "fsync", lambda fd: flushed.append(fd) or real(fd))
    monkeypatch.setattr(flow.os, "sync", lambda: whole.append(1) or everything())
    p = Pipes({"app": {"path": str(data)}}, tmp_path / "copy")
    p.sender.batch(whole=True)
    live = tmp_path / "copy" / "live" / "app"
    assert len(whole) == 1 and len(flushed) < 50 and sorted(int(f.read_text()) for f in live.iterdir()) == list(range(300))
    written = {f.name: f.stat().st_ino for f in live.iterdir()}
    for n in range(300):
        os.utime(data / f"{n}.txt", ns=(10**18 + n, 10**18 + n))
    (data / "7.txt").write_text("new")
    os.chmod(data / "8.txt", 0o640)
    p.sender.batch(whole=True)
    p.close()
    assert len(whole) == 1 and (live / "7.txt").read_text() == "new" and (live / "8.txt").stat().st_mode & 0o777 == 0o640
    assert {f.name: f.stat().st_ino for f in live.iterdir()} == written and (live / "299.txt").stat().st_mtime_ns == 10**18 + 299


def test_an_empty_folder_never_empties_the_copy_and_nothing_is_kept_when_another_is_in_charge(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    for i in range(400):
        (data / f"{i}.txt").write_text(str(i))
    mine = [True]
    p = Pipes({"app": {"path": str(data)}}, tmp_path / "copy", allow=lambda: mine[0])
    p.sender.batch(whole=True)
    for i in range(1, 400):
        os.remove(data / f"{i}.txt")
    said = p.sender.batch(whole=True)
    assert said["gone"] == 0 and "missing" in said["slow"][0]
    assert len(list((tmp_path / "copy" / "live" / "app").iterdir())) == 400
    mine[0] = False
    (data / "0.txt").write_text("changed")
    with pytest.raises(flow.Cut):
        p.sender.batch(whole=True)
    assert (tmp_path / "copy" / "live" / "app" / "0.txt").read_text() == "0"
    p.close()
    data.rename(tmp_path / "away")
    with pytest.raises(flow.Cut):
        flow.Source({"app": {"path": str(data)}}).walk()


def test_an_app_that_dies_with_its_journal_open_is_copied_as_it_was(tmp_path, writers):
    for mode, name in (("WAL", "w.db"), ("DELETE", "d.db")):
        p = writers(name, mode, 5)
        time.sleep(0.4)
        p.send_signal(signal.SIGKILL)
        p.wait()
    for f in (tmp_path / "data").glob("*-shm"):
        f.unlink()
    pipes = Pipes({"app": {"path": str(tmp_path / "data")}}, tmp_path / "copy")
    looks = lambda: {f.name: f.stat().st_mtime_ns for f in (tmp_path / "data").iterdir() if f.is_file() and not f.name.endswith("-shm")}  # noqa: E731
    before = looks()
    said = pipes.sender.batch(whole=True)
    assert not said["slow"]
    assert looks() == before                     # nothing of the app is touched
    seen = copy_of(tmp_path / "copy" / "live" / "app", tmp_path / "look")
    assert check(seen / "w.db") and check(seen / "d.db")
    pipes.close()


def test_as_programs_joined_by_a_pipe(tmp_path, writers):
    writers("app.db", "DELETE", 9)
    here = Path(flow.__file__)
    (tmp_path / "conf.json").write_text(json.dumps({"roots": {"faustus": {"path": str(tmp_path / "data")}}, "tick_s": 0.5}))
    a, b = os.pipe()
    send = subprocess.Popen([sys.executable, str(here), "send", str(tmp_path / "conf.json")], stdin=a, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    keep = subprocess.Popen([sys.executable, str(here), "keep", str(tmp_path / "copy"), "Spark3", "1"], stdin=send.stdout, stdout=b)
    os.close(a)
    os.close(b)
    deadline = time.time() + 15
    while time.time() < deadline and (json.loads((tmp_path / "copy" / "live.json").read_text()) if (tmp_path / "copy" / "live.json").exists() else {}).get("seq", 0) < 4:
        time.sleep(0.1)
    (tmp_path / "copy" / "term.json").write_text(json.dumps({"n": 2, "holder": "Spark1"}))
    assert keep.wait(10) == 0 and send.wait(10) == 3
    assert check(copy_of(tmp_path / "copy" / "live" / "faustus", tmp_path / "look") / "app.db") > 0


random.seed(7)
