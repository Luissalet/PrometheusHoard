"""The nightly copy takes everything that is somebody's, and says what it could not read."""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

KEEP = Path(__file__).resolve().parents[1] / "prometheus_hoard" / "remote" / "keep.py"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="it runs on the Sparks")


def scan(root, stage):
    done = subprocess.run([sys.executable, str(KEEP), json.dumps({"op": "scan", "root": str(root), "parts": ["."], "stage": str(stage)})], capture_output=True, text=True, check=True)
    said = json.loads(done.stdout.strip().splitlines()[-1])
    return {f["p"] for f in json.loads(Path(said["list"]).read_text(encoding="utf-8"))["files"]}, {b["p"] for b in said["bad"]}


def test_a_note_called_journal_goes_and_the_journal_of_a_database_does_not(tmp_path):
    root = tmp_path / "app"
    for name in ("data/viaje-journal/enero.md", "data/mi-journal", "data/ñandú 🦤\n«a».md"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("hola", encoding="utf-8")
    db = sqlite3.connect(root / "data/app.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE t(x)")
    db.commit()
    files, bad = scan(root, tmp_path / "stage")
    db.close()
    assert files == {"data/viaje-journal/enero.md", "data/mi-journal", "data/ñandú 🦤\n«a».md", "data/app.db"} and not bad


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads everything")
def test_a_folder_that_cannot_be_opened_is_said(tmp_path):
    shut = tmp_path / "app/data/cerrada"
    shut.mkdir(parents=True)
    (shut / "nota.md").write_text("hola", encoding="utf-8")
    shut.chmod(0)
    try:
        files, bad = scan(tmp_path / "app", tmp_path / "stage")
    finally:
        shut.chmod(0o755)
    assert not files and bad == {"data/cerrada"}
