"""The nightly copy does not wait for ever for a database that its program never lets go of (a browser's profile)."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

import prometheus_hoard

KEEP = Path(prometheus_hoard.__file__).parent / "remote" / "keep.py"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="the helper runs on a Spark")


def table(path, rows, **pragmas):
    db = sqlite3.connect(path, isolation_level=None)
    for name, value in pragmas.items():
        db.execute(f"PRAGMA {name}={value}")
    db.execute("CREATE TABLE t (a)")
    db.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    return db


def test_a_database_that_stays_locked_goes_as_it_is_and_the_rest_as_always(tmp_path):
    profile = tmp_path / "app" / "data" / "profile"
    profile.mkdir(parents=True)
    ours = table(tmp_path / "app" / "data" / "app.db", 50, journal_mode="WAL")
    browser = [table(profile / name, 7, locking_mode="EXCLUSIVE") for name in ("Cookies", "DIPS", "History")]
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(KEEP), json.dumps({"op": "scan", "root": str(tmp_path / "app"), "stage": str(tmp_path / "stage"), "wait": 1.0})],
                       capture_output=True, text=True, timeout=60)
    said = json.loads(r.stdout.strip().splitlines()[-1])
    assert time.monotonic() - t0 < 12 and said["bad"] == [] and said["dbs"] == 1, said
    files = {f["p"]: f for f in json.loads(Path(said["list"]).read_text())["files"]}
    assert files["data/app.db"]["db"]["tables"] == {"t": 50}
    for name in ("Cookies", "DIPS", "History"):
        row = files[f"data/profile/{name}"]
        assert row["held"] and "db" not in row and row["pieces"] and row["size"] == (profile / name).stat().st_size
    assert sorted(p.name for p in (tmp_path / "stage").iterdir()) == ["0.db", "list.json"]
    for db in (ours, *browser):
        db.close()
