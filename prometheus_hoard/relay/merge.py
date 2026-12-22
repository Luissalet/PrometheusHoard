# prometheus:relay
"""What the Spark that went off had written after its last copy. The other one went on without it, so when both are back there are three states: the copy
both start from (``base``), the last minutes of the one that went off (``old``) and the work of the other (``new``). What only ``old`` has is added to ``new``;
where both touched the same thing the work of the one that went on stays and it is said. Nothing is taken out of ``old``, which is kept beside."""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flow  # noqa: E402

TAILS = ("-wal", "-journal")


def q(name):
    return '"' + name.replace('"', '""') + '"'


def differences(old: dict, base: dict) -> list[str]:
    """The files that are not the same in both, by name; a database counts with its journals."""
    out = set()
    for p in set(old) | set(base):
        if old.get(p) != base.get(p):
            for t in TAILS:
                p = p.removesuffix(t)
            out.add(p)
    return sorted(out)


def bring(src, dst):
    """A database with its journals to where it can be opened."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    for t in ("", *TAILS):
        with contextlib.suppress(FileNotFoundError):
            shutil.copy2(src + t, dst + t)


def tables(db, name):
    rows = db.execute(f"SELECT name, sql FROM {name}.sqlite_master WHERE type='table'").fetchall()
    virtual = [n for n, s in rows if "VIRTUAL TABLE" in (s or "").upper()]
    return {n for n, _ in rows if not n.startswith("sqlite_") and n not in virtual and not any(n.startswith(v + "_") for v in virtual)}


def merge_db(old: str, base: str, new: str) -> dict:
    """Rows of ``old`` that ``base`` did not have, or had otherwise, into ``new``. Counts by table: ``added``, ``changed``, ``both`` (touched on both sides: left)."""
    out = {}
    db = sqlite3.connect(new, isolation_level=None, timeout=30)
    try:
        db.execute("ATTACH ? AS old", (old,))
        db.execute("ATTACH ? AS base", (base,))
        db.execute("BEGIN IMMEDIATE")
        for t in sorted(tables(db, "old") & tables(db, "main")):
            cols = {s: [(r[1], r[5]) for r in db.execute(f"PRAGMA {s}.table_info({q(t)})")] for s in ("old", "base", "main")}
            if cols["old"] != cols["main"] or (cols["base"] and cols["base"] != cols["old"]):
                continue
            names, key = [c for c, _ in cols["old"]], [c for c, k in cols["old"] if k]
            if not cols["base"] or not key:                  # a table without a key only grows: whole rows that are nowhere else
                same = " AND ".join(f"x.{q(c)} IS o.{q(c)}" for c in names)
                gone = f"AND NOT EXISTS (SELECT 1 FROM base.{q(t)} x WHERE {same})" if cols["base"] else ""
                n = db.execute(f"INSERT INTO main.{q(t)} SELECT o.* FROM old.{q(t)} o WHERE NOT EXISTS (SELECT 1 FROM main.{q(t)} x WHERE {same}) {gone}").rowcount if len(names) else 0
                if n > 0:
                    out[t] = {"added": n, "changed": 0, "both": 0}
                continue
            at = lambda x, y: " AND ".join(f"{x}.{q(c)} = {y}.{q(c)}" for c in key)  # noqa: E731
            other = lambda x, y: "(" + (" OR ".join(f"{x}.{q(c)} IS NOT {y}.{q(c)}" for c in names if c not in key) or "0") + ")"  # noqa: E731
            hers = f"FROM old.{q(t)} o LEFT JOIN base.{q(t)} b ON {at('b', 'o')} LEFT JOIN main.{q(t)} n ON {at('n', 'o')}"
            first = q(key[0])
            both = db.execute(f"SELECT count(*) {hers} WHERE (b.{first} IS NULL AND n.{first} IS NOT NULL AND {other('n', 'o')}) OR "
                              f"(b.{first} IS NOT NULL AND {other('b', 'o')} AND (n.{first} IS NULL OR ({other('n', 'b')} AND {other('n', 'o')})))").fetchone()[0]
            change = [r[0] for r in db.execute(f"SELECT o.rowid {hers} WHERE b.{first} IS NOT NULL AND {other('b', 'o')} AND n.{first} IS NOT NULL AND NOT {other('n', 'b')}")] if rowid(db, t) else []
            added = db.execute(f"INSERT OR IGNORE INTO main.{q(t)} SELECT o.* {hers} WHERE b.{first} IS NULL AND n.{first} IS NULL").rowcount
            sets = ", ".join(f"{q(c)} = o.{q(c)}" for c in names if c not in key)
            for r in change:
                db.execute(f"UPDATE main.{q(t)} SET {sets} FROM (SELECT * FROM old.{q(t)} WHERE rowid = ?) o WHERE {at('main.' + q(t), 'o')}", (r,))
            if added > 0 or change or both:
                out[t] = {"added": max(0, added), "changed": len(change), "both": both}
        db.execute("COMMIT")
        said = db.execute("PRAGMA quick_check(1)").fetchone()[0]
        if said != "ok":
            raise sqlite3.DatabaseError(said)
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        db.close()
    return out


def rowid(db, t):
    try:
        db.execute(f"SELECT rowid FROM old.{q(t)} LIMIT 1").fetchone()
        return True
    except sqlite3.OperationalError:
        return False


def last_minutes(roots: dict, base: str, new: str, names: list[str]) -> dict:
    """Go through what differs. ``{"rows", "files", "both": [...], "failed": [...], "tables": {...}}``."""
    out = {"rows": 0, "files": 0, "both": [], "failed": [], "tables": {}}
    work = os.path.join(os.path.dirname(new.rstrip("/")), "merge")
    for p in names:
        app, _, rel = p.partition("/")
        old, was, now = os.path.join(roots[app]["path"], rel), os.path.join(base, p), os.path.join(new, p)
        if not os.path.isfile(old):
            continue
        try:
            if flow.is_db(old):
                if not os.path.exists(now):
                    if not os.path.exists(was):
                        bring(old, now)
                        out["files"] += 1
                    continue
                if not os.path.exists(was):
                    out["both"].append(p)
                    continue
                shutil.rmtree(work, ignore_errors=True)
                for src, name in ((old, "old.db"), (was, "base.db"), (now, "new.db")):
                    bring(src, os.path.join(work, name))
                said = merge_db(*(os.path.join(work, n) for n in ("old.db", "base.db", "new.db")))
                rows = sum(r["added"] + r["changed"] for r in said.values())
                if rows:
                    for t in TAILS:
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(now + t)
                    os.replace(os.path.join(work, "new.db"), now)
                    out["rows"] += rows
                    out["tables"][p] = {t: r for t, r in said.items() if r["added"] or r["changed"]}
                if any(r["both"] for r in said.values()):
                    out["both"].append(p)
            elif not os.path.exists(now) and not os.path.exists(was):
                bring(old, now)
                out["files"] += 1
            elif os.path.exists(now) and os.path.exists(was) and same(now, was):
                shutil.copy2(old, now)
                out["files"] += 1
            else:
                out["both"].append(p)
        except (OSError, sqlite3.Error) as exc:
            out["failed"].append(f"{p}: {type(exc).__name__}: {exc}"[:200])
    shutil.rmtree(work, ignore_errors=True)
    return out


def same(a, b):
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    with open(a, "rb") as x, open(b, "rb") as y:
        while data := x.read(1 << 20):
            if data != y.read(1 << 20):
                return False
    return True


def words(kept: dict) -> tuple[str, str]:
    if not kept:
        return "", ""
    messages = sum(r["added"] for d in kept.get("tables", {}).values() for t, r in d.items() if t == "chat_messages")
    if messages:
        return f"También {messages} mensaje{'s' if messages > 1 else ''} que se escribieron justo antes de apagarse.", f"Also {messages} message{'s' if messages > 1 else ''} written just before it went off."
    if kept.get("rows") or kept.get("files"):
        return "También lo que se escribió justo antes de apagarse.", "Also what was written just before it went off."
    return "", ""
