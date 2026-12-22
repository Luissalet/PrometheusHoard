# prometheus:relay
"""The live copy: what an app writes on one Spark is on another a few seconds later.

``send`` runs where the data is and ``keep`` where the copy lives, joined by one pipe (an SSH session). Nothing is asked of the apps and nothing is written
on their side: a database is read as a power cut would leave it, the file and its journal at one instant, which is what SQLite knows how to open. Only the
64 KiB pieces that changed travel. On the side of the copy a batch is applied when all of it has arrived and is on the disk, so a cut in the middle leaves the
copy of before, whole.

Standard library only; one file, taken to every Spark by ``desk.py``.

    flow.py send <config.json> [--once]     frames on stdout, answers on stdin
    flow.py keep <folder> <from> <term>     frames on stdin, answers on stdout
    flow.py sums <config.json>              one digest per file, to compare both ends"""

from __future__ import annotations

import contextlib
import fcntl
import fnmatch
import hashlib
import json
import os
import select
import shutil
import signal
import sqlite3
import stat
import struct
import sys
import time

CHUNK = 64 * 1024
STEP = 16 * CHUNK
HEAD = struct.Struct(">cIQ")                     # kind, length of the JSON, length of the data
MAGIC = b"SQLite format 3\x00"
TICK_S = 10.0
WALK_S = 20.0
REST, REST_VITAL = 60.0, 12.0                    # a database that took 1 s to read is not read again for a minute; one that matters, for 12 seconds
LOCK_S = 3.0                                     # the longest a writer is made to wait: an app gives up after five seconds
FREE_MIN = 20 * 10**9
JOURNALS = ("-wal", "-journal")
NEVER = ["*.tmp", "*.tmp.*", "*.lock", "*.pid", "*.sock", "*-shm", "__pycache__", "*.pyc", "*.antes-*", "*.placement-tmp"]


class Moved(Exception):
    """It changed while it was being read."""


class Cut(Exception):
    """The other end is gone."""


def digest(data) -> bytes:
    return hashlib.sha256(data).digest()[:12]


def matches(rel: str, pattern: str) -> bool:
    """``rel`` is what the pattern names, is inside it, or is on the way to it."""
    return all(fnmatch.fnmatch(a, b) for a, b in zip(rel.split("/"), pattern.split("/")))


def left_out(rel: str, skip: list[str]) -> bool:
    """``skip`` says what does not go; when some of it starts with ``!``, only that goes."""
    name, only = rel.rsplit("/", 1)[-1], [s[1:] for s in skip if s.startswith("!")]
    if only and not any(matches(rel, s) for s in only):
        return True
    return any(fnmatch.fnmatch(name, s) for s in NEVER) or any(rel == s or fnmatch.fnmatch(rel, s) for s in skip)


def sign(path: str):
    """What tells one state of a file from the next. None when it is not there."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def is_db(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == MAGIC
    except OSError:
        return False


def blocks(fd: int, size: int):
    """(index, bytes) of every piece. What was not in memory is not left in memory either: the model needs that room."""
    for off in range(0, size, STEP):
        want = min(STEP, size - off)
        buf = bytearray(want)
        try:
            got = os.preadv(fd, [buf], off, os.RWF_NOWAIT)
        except (OSError, AttributeError):
            got = 0
        if got < want:
            data = os.pread(fd, want, off)
            if len(data) < want:
                raise Moved()
            if got == 0:
                with contextlib.suppress(OSError):
                    os.posix_fadvise(fd, off, want, os.POSIX_FADV_DONTNEED)
        else:
            data = buf
        view = memoryview(data)
        for i in range(0, want, CHUNK):
            yield (off + i) // CHUNK, view[i:i + CHUNK]


@contextlib.contextmanager
def pinned(path: str, wait: float = 20.0):
    """A read transaction: while it is open nobody changes the state it sees (a WAL is not started over, a plain file is not written)."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=wait, isolation_level=None)
    try:
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
        yield
    finally:
        with contextlib.suppress(sqlite3.Error):
            db.rollback()
        db.close()


# ============================================================================================ the pipe
def put(out, kind: bytes, head: dict, data=b"") -> None:
    text = json.dumps(head, separators=(",", ":")).encode()
    try:
        out.write(HEAD.pack(kind, len(text), len(data)))
        out.write(text)
        if len(data):
            out.write(data)
    except (BrokenPipeError, ValueError, OSError) as exc:
        raise Cut(str(exc)) from exc


def take(src, n: int) -> bytes:
    parts, left = [], n
    while left:
        got = src.read(left)
        if not got:
            raise Cut("the pipe closed")
        parts.append(got)
        left -= len(got)
    return b"".join(parts)


def get(src):
    kind, n, m = HEAD.unpack(take(src, HEAD.size))
    head = json.loads(take(src, n))
    return kind, head, take(src, m) if m else b""


# ============================================================================================ where the data is
class Source:
    """The folders of the apps, as ``app/path`` names. ``roots``: ``{"faustus": {"path": ".../data", "skip": ["cache", ...]}}``."""

    def __init__(self, roots: dict, *, clock=time.time):
        self.roots = {app: {"path": os.path.realpath(os.path.expanduser(r["path"])), "skip": r.get("skip") or []} for app, r in roots.items()}
        self.vital = {f"{app}/{v}" for app, r in roots.items() for v in r.get("vital") or []}
        self.clock = clock
        self.kinds: dict[str, tuple[int, bool]] = {}
        self.rest: dict[str, float] = {}         # database -> not before
        self.late: dict[str, float] = {}         # database -> waiting since
        self.names: list[str] = []
        self.links: dict[str, str] = {}
        self.walked = -1e9
        self.took = 0.0
        self.until = float("inf")

    def full(self, p: str) -> str:
        app, _, rel = p.partition("/")
        return os.path.join(self.roots[app]["path"], rel)

    def walk(self) -> None:
        names, links = [], {}
        for app, root in self.roots.items():
            if not os.path.isdir(root["path"]):
                raise Cut(f"{root['path']} is not there")
            todo = [""]
            while todo:
                rel = todo.pop()
                try:
                    entries = list(os.scandir(os.path.join(root["path"], rel)))
                except OSError:
                    continue
                for e in entries:
                    r = f"{rel}/{e.name}" if rel else e.name
                    if left_out(r, root["skip"]):
                        continue
                    if e.is_symlink():
                        links[f"{app}/{r}"] = os.readlink(e.path)
                    elif e.is_dir(follow_symlinks=False):
                        todo.append(r)
                    elif e.is_file(follow_symlinks=False):
                        names.append(f"{app}/{r}")
        self.names, self.links = sorted(names), links

    def is_db(self, p: str, sig) -> bool:
        old = self.kinds.get(p)
        if old is None or old[0] != sig[0] or (sig[1] and not old[2]):
            old = self.kinds[p] = (sig[0], is_db(self.full(p)), sig[1])
        return old[1]

    def groups(self, *, fresh: bool = False):
        """Every file on its own, and every database with its journals: ``(name, [names], database?)``."""
        now = time.monotonic()
        if fresh or now - self.walked >= WALK_S or not self.names:
            self.walk()
            self.walked = now
        have = set(self.names)
        for p in self.names:
            if p.endswith(JOURNALS) and p.rsplit("-", 1)[0] in have:
                continue
            sig = sign(self.full(p))
            if sig is None:
                yield p, [p], False
            elif self.is_db(p, sig):
                yield p, [p, *(p + j for j in JOURNALS)], True
            else:
                yield p, [p], False

    # ------------------------------------------------------------------ reading
    def _file(self, p: str, emit, there) -> dict | None:
        path = self.full(p)
        if there is not None and sign(path) == there:
            return None                           # the other end has exactly this
        fd = os.open(path, os.O_RDONLY)
        self.held.append(fd)                      # closed when the whole group is read: closing one would drop SQLite's own locks of this process
        st = os.fstat(fd)
        emit(p, None, None)
        for i, data in blocks(fd, st.st_size):
            if time.monotonic() > self.until:
                raise Moved()
            emit(p, i, data)
        return {"size": st.st_size, "mode": stat.S_IMODE(st.st_mode), "mtime": st.st_mtime_ns}

    def _journal(self, p: str, emit):
        """A WAL may be started over by a writer even while a reader is there (when all of it was already in the database). Read whole between two looks at its
        head: never the old head with new pages behind it."""
        path = self.full(p)
        for _ in range(20):
            try:
                with open(path, "rb") as fh:
                    head = fh.read(32)
                    if not head:
                        return None
                    fh.seek(0)
                    st, data = os.fstat(fh.fileno()), fh.read()
                    fh.seek(0)
                    if fh.read(32) != head or data[:32] != head:
                        continue
            except FileNotFoundError:
                return None
            emit(p, None, None)
            for off in range(0, len(data), CHUNK):
                emit(p, off // CHUNK, data[off:off + CHUNK])
            return {"size": len(data), "mode": stat.S_IMODE(st.st_mode), "mtime": st.st_mtime_ns}
        raise Moved()

    def read(self, names: list[str], db: bool, emit, void, there: dict) -> dict:
        """The files of a group as they were at one instant: ``{name: {size, mode, mtime}}``; None for one the other end already has like that (``there``:
        the signature it was sent with); one that does not exist does not appear. A database whose file has not changed only sends its WAL."""
        self.held: list[int] = []
        alone = False                             # nobody has it open and it cannot be opened to read: it does not move either
        try:
            for turn in range(4):
                self.took = time.monotonic()
                paths = [self.full(p) for p in names]
                before = [sign(x) for x in paths]
                if before[0] is None:
                    return {}
                young = max((s[2] for s in before if s), default=0)
                if time.time_ns() - young < 20_000_000:        # two writes this close may leave the same time on the file
                    time.sleep(0.03)
                    before = [sign(x) for x in paths]
                busy = db and before[1] and before[1][1] > 0   # a WAL with something in it: read it with the door held
                try:
                    if db and (busy or turn > 1) and not alone:      # it does not stop: its writers wait while it is read
                        with pinned(paths[0]):
                            self.until = float("inf") if busy else time.monotonic() + LOCK_S      # with a WAL nobody waits for this
                            out = {names[0]: self._file(names[0], emit, there.get(names[0]))}
                            row = self._journal(names[1], emit)
                            if row:
                                out[names[1]] = row
                            self._close()
                        return out
                    out = {}
                    for p, sig in zip(names, before):
                        if sig is not None:
                            out[p] = self._file(p, emit, there.get(p))
                    if [sign(x) for x in paths] == before:
                        return out
                except sqlite3.OperationalError:
                    alone = True
                except (Moved, FileNotFoundError):
                    pass
                self.until = float("inf")
                self._close()
                void(names)
                time.sleep(0.2 * (turn + 1))
            raise Moved(names[0])
        finally:
            self.until = float("inf")
            self._close()

    def _close(self) -> None:
        for fd in self.held:
            with contextlib.suppress(OSError):
                os.close(fd)
        self.held = []


class Sender:
    """What the other end has, and what it lacks. Its own word is what counts: on joining it lists the digests of what is really on its disk."""

    def __init__(self, source: Source, src, out, *, clock=time.time):
        self.source, self.src, self.out, self.clock = source, src, out, clock
        self.has: dict[str, list] = {}           # name -> [signature here when it was sent, size, digests]
        self.links: dict[str, str] = {}
        self.seq = 0

    def join(self) -> dict:
        kind, head, data = get(self.src)
        if kind != b"H":
            raise Cut("unexpected greeting")
        at = 0
        for p, size, n in head["files"]:
            self.has[p] = [None, size, [data[at + i * 12:at + i * 12 + 12] for i in range(n)]]
            at += n * 12
        self.links = head.get("links") or {}
        return head

    def batch(self, *, whole: bool = False) -> dict:
        """One round. ``whole``: everything as it is now, without leaving anything for later."""
        t0, self.seq = self.clock(), self.seq + 1
        put(self.out, b"B", {"seq": self.seq, "at": t0})
        rows, seen, sent, slow = {}, set(), 0, []
        new: dict[str, list] = {}

        def emit(p, i, data):
            nonlocal sent
            if i is None:
                new[p] = []
                return
            mark = digest(data)
            old = self.has.get(p)
            new[p].append(mark)
            if old is None or i >= len(old[2]) or old[2][i] != mark:
                put(self.out, b"C", {"p": p, "i": i}, data)
                sent += len(data)

        def void(names):
            for p in names:
                if new.pop(p, None) is not None:
                    put(self.out, b"V", {"p": p})

        for name, names, db in self.source.groups(fresh=whole):
            sigs = {p: sign(self.source.full(p)) for p in names}
            seen.update(p for p in names if p in self.has)       # whatever happens below, what is not read is not deleted
            if all((self.has.get(p) or [0])[0] == s if s else p not in self.has for p, s in sigs.items()):
                continue
            if db and not whole and time.monotonic() < self.source.rest.get(name, 0):
                self.source.late.setdefault(name, t0)
                continue
            try:
                got = self.source.read(names, db, emit, void, {p: self.has[p][0] for p in names if p in self.has})
            except Moved:
                self.source.late.setdefault(name, t0)
                slow.append(name)
                continue
            self.source.late.pop(name, None)
            if db:
                self.source.rest[name] = time.monotonic() + (REST_VITAL if name in self.source.vital else REST) * (time.monotonic() - self.source.took)
            for p in names:
                if p in got and got[p] is None:
                    seen.add(p)
                elif p in got:
                    seen.add(p)
                    rows[p] = got[p]
                    # The signature is the one of before reading: whatever came later is seen as a change the next time.
                    self.has[p] = [sigs[p] if got[p]["size"] == (sigs[p] or (0, -1))[1] else None, got[p]["size"], new.pop(p)]
                else:
                    seen.discard(p)
        gone = sorted(set(self.has) - seen)
        ended = [p for p in gone if p.partition("/")[0] not in self.source.roots]      # an app that does not live here any more
        if len(gone) - len(ended) > max(200, len(self.has) // 3):         # a folder being changed for another, or a disk that went away: the copy is worth more
            slow.append(f"{len(gone) - len(ended)} files missing")
            gone = ended
        for p in gone:
            del self.has[p]
        links = self.source.links if self.source.links != self.links else None
        self.links = self.source.links
        head = {"seq": self.seq, "at": t0, "files": rows, "gone": gone, "links": links, "late": dict(self.source.late), "sent": sent}
        put(self.out, b"E", head)
        self.out.flush()
        kind, said, _ = get(self.src)
        if kind != b"A" or said.get("seq") != self.seq:
            raise Cut(said.get("error") or "unexpected answer")
        return {"seq": self.seq, "at": t0, "sent": sent, "files": len(rows), "gone": len(gone), "slow": slow, "has": len(self.has), "late": len(self.source.late), "seconds": round(self.clock() - t0, 2)}


# ============================================================================================ where the copy lives
class Keeper:
    """``live/`` is the copy, ``live.json`` says of when it is, ``inbox/`` is where a batch waits until all of it is here."""

    def __init__(self, folder: str, *, sender: str = "", allow=lambda: True, clock=time.time):
        self.folder = os.path.expanduser(folder)
        self.live, self.inbox = os.path.join(self.folder, "live"), os.path.join(self.folder, "inbox")
        self.sender, self.allow, self.clock = sender, allow, clock
        os.makedirs(self.live, mode=0o700, exist_ok=True)
        os.makedirs(self.inbox, mode=0o700, exist_ok=True)

    @contextlib.contextmanager
    def alone(self):
        with open(os.path.join(self.folder, "live.lock"), "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            yield

    @contextlib.contextmanager
    def only(self):
        """One keeper at a time. The one before may be the end of a connection that died without saying so: the new one takes its place."""
        with open(os.path.join(self.inbox, "keeper"), "a+") as fh:
            for turn in range(50):
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    fh.seek(0)
                    with contextlib.suppress(ValueError, OSError):
                        if turn == 0:
                            os.kill(int(fh.read()), signal.SIGTERM)
                    time.sleep(0.2)
            else:
                raise Cut("another one is keeping this copy")
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()
            yield

    def path(self, p: str) -> str:
        full = os.path.normpath(os.path.join(self.live, p))
        if not full.startswith(self.live + os.sep):
            raise ValueError(f"outside the copy: {p}")
        return full

    def names(self):
        for here, dirs, files in os.walk(self.live):
            for d in list(dirs):
                if os.path.islink(os.path.join(here, d)):
                    dirs.remove(d)
                    files.append(d)
            for n in files:
                yield os.path.relpath(os.path.join(here, n), self.live)

    def hello(self) -> tuple[dict, bytes]:
        files, links, data = [], {}, bytearray()
        for p in sorted(self.names()):
            full = self.path(p)
            if os.path.islink(full):
                links[p] = os.readlink(full)
                continue
            fd = os.open(full, os.O_RDONLY)
            try:
                size, n = os.fstat(fd).st_size, 0
                for _i, block in blocks(fd, size):
                    data += digest(block)
                    n += 1
            finally:
                os.close(fd)
            files.append([p, size, n])
        return {"files": files, "links": links, "made": self.said()}, bytes(data)

    def said(self) -> dict:
        try:
            with open(os.path.join(self.folder, "live.json"), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def settle(self) -> bool:
        """Finish a batch that was complete when something was cut. Applying it twice gives the same."""
        note = os.path.join(self.inbox, "batch.json")
        try:
            with open(note, encoding="utf-8") as fh:
                batch = json.load(fh)
        except (OSError, ValueError):
            return False
        self.apply(batch)
        return True

    @staticmethod
    def dress(full: str, row: dict) -> bool:
        """A file whose bytes are already right: its mode and its date. False when there is no such file, or it has another size."""
        try:
            st = os.lstat(full)
            if not stat.S_ISREG(st.st_mode) or st.st_size != row["size"]:
                return False
            if st.st_mode & 0o777 != row["mode"] | 0o600:
                os.chmod(full, row["mode"] | 0o600)
            if st.st_mtime_ns != row["mtime"]:
                os.utime(full, ns=(row["mtime"], row["mtime"]))
            return True
        except FileNotFoundError:
            return False

    def apply(self, batch: dict) -> None:
        spool = os.open(os.path.join(self.inbox, "spool"), os.O_RDONLY)
        try:
            by: dict[str, list] = {}
            for p, i, at, n in batch["pieces"]:
                by.setdefault(p, []).append((i, at, n))
            for p in batch["gone"]:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(self.path(p))
            many = sum(p in by for p in batch["files"]) > 64     # one flush for all of them: file by file, a whole folder took minutes with the apps stopped
            for p, row in batch["files"].items():
                full = self.path(p)
                if p not in by and self.dress(full, row):         # the same bytes: only its date or its mode, if anything
                    continue
                os.makedirs(os.path.dirname(full), exist_ok=True)
                if os.path.islink(full):
                    os.remove(full)
                fd = os.open(full, os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    for i, at, n in by.get(p, ()):
                        os.pwrite(fd, os.pread(spool, n, at), i * CHUNK)
                    os.ftruncate(fd, row["size"])
                    os.fchmod(fd, row["mode"] | 0o600)
                    if not many:
                        os.fsync(fd)
                finally:
                    os.close(fd)
                os.utime(full, ns=(row["mtime"], row["mtime"]))
            if batch.get("links") is not None:
                for p, to in batch["links"].items():
                    full = self.path(p)
                    if os.path.lexists(full):
                        os.remove(full)
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    os.symlink(to, full)
            if many:
                os.sync()
        finally:
            os.close(spool)
        save(os.path.join(self.folder, "live.json"), {"from": batch.get("from"), "seq": batch["seq"], "at": batch["at"], "late": batch.get("late") or {}, "kept": self.clock()})
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(self.inbox, "batch.json"))

    def serve(self, src, out) -> None:
        with self.only():
            self._serve(src, out)

    def _serve(self, src, out) -> None:
        with self.alone():
            self.settle()
            head, data = self.hello()
        put(out, b"H", head, data)
        out.flush()
        spool = None
        try:
            while True:
                kind, head, data = get(src)
                if kind == b"B":
                    if spool:
                        spool.close()
                    spool, pieces, at = open(os.path.join(self.inbox, "spool"), "wb"), [], 0
                elif kind == b"C":
                    spool.write(data)
                    pieces.append([head["p"], head["i"], at, len(data)])
                    at += len(data)
                elif kind == b"V":
                    pieces = [x for x in pieces if x[0] != head["p"]]
                elif kind == b"E":
                    spool.flush()
                    if at and shutil.disk_usage(self.folder).free < FREE_MIN:
                        raise OSError("the disk of the copy is almost full")
                    os.fsync(spool.fileno())
                    with self.alone():
                        if not self.allow():                 # from here on the data of this side is the good one
                            raise Cut("somebody else is in charge now")
                        batch = {**head, "pieces": pieces, "from": self.sender}
                        if head["files"] or head["gone"] or head.get("links") is not None:
                            save(os.path.join(self.inbox, "batch.json"), batch)
                            self.apply(batch)
                        else:
                            save(os.path.join(self.folder, "live.json"), {"from": self.sender, "seq": head["seq"], "at": head["at"], "late": head.get("late") or {}, "kept": self.clock()})
                    put(out, b"A", {"seq": head["seq"], "free": shutil.disk_usage(self.folder).free})
                    out.flush()
        finally:
            if spool:
                spool.close()


def save(path: str, value) -> None:
    """Written whole and on the disk, or not at all."""
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(value, fh, separators=(",", ":"), ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    with contextlib.suppress(OSError):
        d = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)


def sums(roots: dict) -> dict[str, str]:
    source = Source(roots)
    source.walk()
    out = {}
    for p in source.names:
        h = hashlib.sha256()
        with open(source.full(p), "rb") as fh:
            while data := fh.read(1 << 20):
                h.update(data)
        out[p] = h.hexdigest()[:32]
    return out


def main(argv: list[str]) -> int:
    with contextlib.suppress(OSError):
        os.nice(10)
    if argv[:1] == ["keep"] and len(argv) >= 4:
        folder, sender, term = argv[1], argv[2], int(argv[3])
        note = os.path.join(os.path.expanduser(folder), "term.json")

        def allow() -> bool:
            try:
                with open(note, encoding="utf-8") as fh:
                    now = json.load(fh)
                return now["holder"] == sender and now["n"] <= term
            except (OSError, ValueError, KeyError):
                return True
        try:
            Keeper(folder, sender=sender, allow=allow).serve(sys.stdin.buffer, sys.stdout.buffer)
        except Cut as exc:
            print(f"flow: {exc}", file=sys.stderr)
        return 0
    if argv[:1] == ["send"] and len(argv) >= 2:
        with open(os.path.expanduser(argv[1]), encoding="utf-8") as fh:
            conf = json.load(fh)
        sender = Sender(Source(conf["roots"]), sys.stdin.buffer, sys.stdout.buffer)
        try:
            head = sender.join()
            print(json.dumps({"joined": len(head["files"]), "made": head.get("made")}), file=sys.stderr, flush=True)
            while True:
                t0 = time.monotonic()
                print(json.dumps(sender.batch(whole="--once" in argv)), file=sys.stderr, flush=True)
                if "--once" in argv:
                    return 0
                # The other end says nothing between rounds; if it closes, there is something to read.
                if select.select([sys.stdin.buffer], [], [], max(0.5, float(conf.get("tick_s") or TICK_S) - (time.monotonic() - t0)))[0]:
                    raise Cut("the other end closed")
        except Cut as exc:
            print(json.dumps({"cut": str(exc)}), file=sys.stderr, flush=True)
            return 3
    if argv[:1] == ["sums"] and len(argv) >= 2:
        with open(os.path.expanduser(argv[1]), encoding="utf-8") as fh:
            print(json.dumps(sums(json.load(fh)["roots"])))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
