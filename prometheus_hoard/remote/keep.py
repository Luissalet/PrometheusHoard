# prometheus:keep
"""The nightly copy of what lives on one Spark, kept on another. Standard library only; it runs on both.

The store (``~/.local/share/prometheus-house/copies``) holds pieces named by their SHA-256 (big files are cut every MiB, so a database of 2 GB
that changed a little sends a little) and one list per app and night with the pieces of every file. A list is written last, when all its pieces
are there, so a copy cut short is never taken for a good one.

On the Spark that has the data:   ``scan`` (databases with SQLite's own online copy, checked and counted), ``send`` (pieces to stdout), ``swap`` (put a
rebuilt folder in place, keeping the one there was) and ``unswap``.
On the one that keeps it:         ``missing``, ``receive`` (pieces from stdin), ``commit``, ``prove`` (rebuild every database and check it says the same,
read back every piece), ``boot`` (start the app with the rebuilt data where nothing outside can be reached), ``list``, ``prune``.
On either:                        ``rebuild`` (files of a list from the pieces there are)."""
import fcntl, fnmatch, hashlib, json, os, re, shutil, signal, socket, sqlite3, struct, subprocess, sys, time, urllib.request, zlib

PIECE = 1024 * 1024
MAGIC = b"SQLite format 3\x00"
PLACE = os.path.join(os.path.expanduser("~"), ".local", "share", "prometheus-house")
# What an app makes again by itself, by the name of the folder or the file, anywhere in the tree.
SKIP = ["__pycache__", "*.pyc", "*_cache", "*-cache", ".cache", "Code Cache", "GPUCache", "GrShaderCache", "ShaderCache", "node_modules", "*.tmp", "*.lock", "*.pid",
        "*.sock", ".git", "*.antes-*", "*.copia-*"]
# These names are the app's own only near the top; deeper, a folder called «logs» may be somebody's notes.
SKIP_NEAR = ["cache", "Cache", "logs", "tmp", "*.log", "*.log.*"]
NEAR = 3


def q(name):
    return '"' + name.replace('"', '""') + '"'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pieces(path):
    out = []
    with open(path, "rb") as fh:
        while chunk := fh.read(PIECE):
            out.append(sha(chunk))
    return out


def left_out(rel, extra=()):
    name = os.path.basename(rel)
    names = [*SKIP, *extra, *(SKIP_NEAR if rel.count(os.sep) < NEAR else [])]
    return any(fnmatch.fnmatch(name, s) for s in names)


def beside(path):
    """What SQLite leaves beside a database is already inside its copy. A note or a folder called «viaje-journal» is somebody's."""
    return any(path.endswith(tail) and os.path.isfile(path[:-len(tail)]) for tail in ("-wal", "-shm", "-journal"))


def is_db(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == MAGIC
    except OSError:
        return False


def dump(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(value, fh, separators=(",", ":"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def note(**row):
    print("@@" + json.dumps(row), file=sys.stderr, flush=True)


# ----------------------------------------------------------------------------------------------- where the data is
class Held(Exception):
    """A database that the program using it never lets go of, as a browser does with those of its profile."""


def copy_db(src, dst, wait=20.0):
    """SQLite's online copy: whole and coherent with the app open and writing. ``Held`` when nobody lets it be read in ``wait`` seconds:
    left to itself, SQLite would ask again for ever."""
    a = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=min(wait, 5.0))
    b = sqlite3.connect(dst)
    until = time.monotonic() + wait

    def turn(status, _left, _total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() >= until:
            raise Held(src)
    try:
        a.backup(b, progress=turn, sleep=0.1)
        b.execute("PRAGMA journal_mode=DELETE")
    finally:
        a.close()
        b.close()


def describe(path):
    """What a database says of itself: sound or not, and how many rows each table has."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=60)
    try:
        said = db.execute("PRAGMA quick_check(3)").fetchall()
        sound = said == [("ok",)]
        tables = {}
        for (name, sql) in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
            if name.startswith("sqlite_") or "VIRTUAL TABLE" in (sql or "").upper():
                continue                                    # a virtual table counts through its own shadow tables
            try:
                tables[name] = db.execute(f"SELECT COUNT(*) FROM {q(name)}").fetchone()[0]
            except sqlite3.DatabaseError as exc:
                sound, said = False, [(str(exc),)]
        return {"sound": sound, "error": "" if sound else "; ".join(str(r[0]) for r in said)[:300], "tables": tables}
    except sqlite3.DatabaseError as exc:
        return {"sound": False, "error": str(exc)[:300], "tables": {}}
    finally:
        db.close()


def scan(a):
    """The list of an app: every file with its pieces. Databases are first copied to ``stage``, where ``send`` reads them later."""
    root, stage, skip = os.path.realpath(os.path.expanduser(a["root"])), os.path.expanduser(a["stage"]), a.get("skip") or []
    before = {f["p"]: f for f in (load(os.path.expanduser(a["before"]), {}) or {}).get("files", [])} if a.get("before") else {}
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage, mode=0o700)
    files, links, folders, dbs, bad = [], [], [], {}, []
    held = set()                                            # folders with a database that nobody lets go of: the ones beside it are asked only once
    for base in a.get("parts") or ["."]:
        top = os.path.normpath(os.path.join(root, base))
        shut = lambda exc: bad.append({"p": os.path.relpath(exc.filename or top, root), "error": f"{type(exc).__name__}: {exc}"[:200]})  # noqa: E731 - a folder that cannot be opened is said, not passed over
        walk = [(os.path.dirname(top), [], [os.path.basename(top)])] if os.path.isfile(top) else os.walk(top, onerror=shut)
        for here, dirs, names in walk:
            for d in list(dirs):
                full = os.path.join(here, d)
                if left_out(os.path.relpath(full, root), skip):
                    dirs.remove(d)
                elif os.path.islink(full):
                    links.append({"p": os.path.relpath(full, root), "to": os.readlink(full)})
                    dirs.remove(d)
            if not dirs and not names:
                folders.append(os.path.relpath(here, root))
            for n in sorted(names):
                full = os.path.join(here, n)
                rel = os.path.relpath(full, root)
                if left_out(rel, skip) or beside(full):
                    continue
                try:
                    st = os.lstat(full)
                    if os.path.islink(full):
                        links.append({"p": rel, "to": os.readlink(full)})
                        continue
                    if not os.path.isfile(full):
                        continue
                    row = {"p": rel, "size": st.st_size, "mode": st.st_mode & 0o777, "mtime": st.st_mtime_ns}
                    if st.st_size and is_db(full):
                        name = str(len(dbs)) + ".db"
                        try:
                            copy_db(full, os.path.join(stage, name), 0.2 if here in held else float(a.get("wait", 20)))
                        except Held:                            # its bytes as they are now: a browser mends its own on opening
                            held.add(here)
                            row["held"] = True
                            os.unlink(os.path.join(stage, name))
                        except sqlite3.DatabaseError as exc:    # damaged or not SQLite after all: its bytes go as they are, and it is said
                            bad.append({"p": rel, "error": str(exc)[:200]})
                        else:
                            staged = os.path.join(stage, name)
                            row.update(db=describe(staged), staged=name, size=os.path.getsize(staged), pieces=pieces(staged))
                            dbs[rel] = name
                            if not row["db"]["sound"]:
                                bad.append({"p": rel, "error": row["db"]["error"]})
                            files.append(row)
                            continue
                    old = before.get(rel)
                    same = old and "db" not in old and old["size"] == st.st_size and old["mtime"] == st.st_mtime_ns
                    row["pieces"] = old["pieces"] if same else pieces(full)
                    files.append(row)
                except OSError as exc:
                    bad.append({"p": rel, "error": f"{type(exc).__name__}: {exc}"[:200]})
    out = {"root": root, "files": files, "links": links, "folders": folders, "bad": bad, "made": time.time(), "bytes": sum(f["size"] for f in files)}
    dump(os.path.join(stage, "list.json"), out)
    return {"list": os.path.join(stage, "list.json"), "files": len(files), "bytes": out["bytes"], "dbs": len(dbs), "bad": bad}


def again(a):
    """The files that changed between the list and the transfer, listed as they are now; one that is gone leaves the list."""
    path = os.path.expanduser(a["list"])
    d, left = load(path), set(a["files"])
    files = []
    for f in d["files"]:
        if f["p"] in left and not f.get("staged"):
            full = os.path.join(d["root"], f["p"])
            try:
                st = os.lstat(full)
                f = {"p": f["p"], "size": st.st_size, "mode": st.st_mode & 0o777, "mtime": st.st_mtime_ns, "pieces": pieces(full)}
            except OSError:
                continue
        files.append(f)
    d["files"] = files
    dump(path, d)
    return {"files": len(files)}


def wants(a):
    """The pieces needed to bring back a copy, or a part of it, written down for ``send``; and its list, for the other side."""
    d, files, links, folders = find(a)
    names = sorted({n for f in files for n in f["pieces"]})
    dump(os.path.expanduser(a["want"]), names)
    dump(os.path.expanduser(a["list_to"]), {**d, "files": files, "links": links, "folders": folders})
    return {"files": len(files), "pieces": len(names), "bytes": sum(f["size"] for f in files)}


def send(a):
    """The pieces asked for, one after another: name, length, bytes (deflated when that saves something)."""
    out, want = sys.stdout.buffer, set(load(os.path.expanduser(a["want"]), []))
    if a.get("store"):                                       # from the store of copies, going back home
        for name in sorted(want):
            with open(blob(a["store"], name), "rb") as fh:
                data = fh.read()
            out.write(name.encode() + len(data).to_bytes(8, "big") + data)
        out.flush()
        return None
    listing = load(os.path.expanduser(a["list"]))
    stage = os.path.dirname(os.path.expanduser(a["list"]))
    for f in listing["files"]:
        if want.isdisjoint(f["pieces"]):
            continue
        path = os.path.join(stage, f["staged"]) if f.get("staged") else os.path.join(listing["root"], f["p"])
        try:
            with open(path, "rb") as fh:
                for name in f["pieces"]:
                    chunk = fh.read(PIECE)
                    if name not in want or sha(chunk) != name:   # changed since the list was made: it stays missing and the next round lists it again
                        continue
                    want.discard(name)
                    small = zlib.compress(chunk, 1)
                    data = b"z" + small if len(small) < len(chunk) * 0.95 else b"r" + chunk
                    out.write(name.encode() + len(data).to_bytes(8, "big") + data)
        except OSError:
            continue
    out.flush()
    return None


# ----------------------------------------------------------------------------------------------- where it is kept
def blob(store, name):
    return os.path.join(os.path.expanduser(store), "pieces", name[:2], name)


class Damaged(Exception):
    pass


def piece(store, name):
    try:
        with open(blob(store, name), "rb") as fh:
            data = fh.read()
        raw = zlib.decompress(data[1:]) if data[:1] == b"z" else data[1:]
    except (OSError, zlib.error) as exc:
        raise Damaged(name, f"{type(exc).__name__}: {exc}") from exc
    if sha(raw) != name:
        raise Damaged(name, "its content is not what its name says")
    return raw


def missing(a):
    store = os.path.expanduser(a["store"])
    want = {n for f in load(os.path.expanduser(a["list"]))["files"] for n in f["pieces"]}
    have = {n for sub in os.listdir(os.path.join(store, "pieces")) for n in os.listdir(os.path.join(store, "pieces", sub))} if os.path.isdir(os.path.join(store, "pieces")) else set()
    lack = sorted(want - have)
    dump(os.path.expanduser(a["want"]), lack)
    return {"missing": len(lack), "pieces": len(want)}


def receive(a):
    store, src, got, size = os.path.expanduser(a["store"]), sys.stdin.buffer, 0, 0
    os.makedirs(os.path.join(store, "pieces"), mode=0o700, exist_ok=True)
    while head := src.read(72):
        if len(head) < 72:
            raise ValueError("the transfer was cut")
        name, length = head[:64].decode(), int.from_bytes(head[64:], "big")
        data = src.read(length)
        if len(data) < length:
            raise ValueError("the transfer was cut")
        raw = zlib.decompress(data[1:]) if data[:1] == b"z" else data[1:]
        if sha(raw) != name:
            raise ValueError(f"piece {name[:12]} arrived damaged")
        path = blob(store, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".part", "wb") as fh:
            fh.write(data)
        os.replace(path + ".part", path)
        got, size = got + 1, size + length
    return {"received": got, "bytes": size}


def lists(store):
    out, base = [], os.path.join(os.path.expanduser(store), "lists")
    for app in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        for n in sorted(os.listdir(os.path.join(base, app))):
            if n.endswith(".json"):
                out.append((app, n[:-5], os.path.join(base, app, n)))
    return out


def hurt(d):
    """The databases that were already damaged where they live when this copy was made."""
    names = {b["p"] for b in d.get("bad") or []}
    return sorted({f["p"] for f in d.get("files", []) if (f.get("db") and not f["db"]["sound"]) or (f["p"] in names and f["p"].endswith((".db", ".sqlite", ".sqlite3")))})


def head_of(app, stamp, path):
    d = load(path) or {}
    return {"app": app, "stamp": stamp, "made": d.get("made"), "from": d.get("from"), "files": len(d.get("files", [])), "bytes": d.get("bytes"), "sent": d.get("sent"),
            "dbs": sum(1 for f in d.get("files", []) if f.get("db")), "bad": d.get("bad") or [], "hurt": hurt(d), "proof": d.get("proof")}


def commit(a):
    d = load(os.path.expanduser(a["list"]))
    lack = [f["p"] for f in d["files"] if any(not os.path.exists(blob(a["store"], n)) for n in f["pieces"])]
    if lack:
        return {"ok": False, "missing": lack[:50], "count": len(lack)}
    d.update(a.get("extra") or {})
    path = os.path.join(os.path.expanduser(a["store"]), "lists", a["app"], a["stamp"] + ".json")
    dump(path, d)
    return {"ok": True, **head_of(a["app"], a["stamp"], path)}


def put(store, f, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        for n in f["pieces"]:
            fh.write(piece(store, n))
    os.chmod(path, f["mode"])
    os.utime(path, ns=(f["mtime"], f["mtime"]))


def find(a):
    """The list to work on, and only the files under ``only`` when it is given."""
    d = load(os.path.expanduser(a["list"]) if a.get("list") else os.path.join(os.path.expanduser(a["store"]), "lists", a["app"], a["stamp"] + ".json"))
    if d is None:
        raise ValueError(f"there is no copy of {a.get('app')} from {a.get('stamp')}")
    only = [o.strip("/") for o in a.get("only") or []]
    inside = lambda p: not only or any(p == o or p.startswith(o + "/") for o in only)  # noqa: E731
    return d, [f for f in d["files"] if inside(f["p"])], [ln for ln in d["links"] if inside(ln["p"])], [p for p in d["folders"] if inside(p)]


def rebuild(a):
    dest = os.path.expanduser(a["dest"])
    _d, files, links, folders = find(a)
    if not files:
        raise ValueError("nothing in that copy matches")
    need = sum(f["size"] for f in files)
    os.makedirs(dest, mode=0o700, exist_ok=True)
    if shutil.disk_usage(dest).free < need + 2 * 10**9:
        raise ValueError(f"{need / 1e9:.1f} GB do not fit there")
    for f in files:
        put(a["store"], f, os.path.join(dest, f["p"]))
    for p in folders:
        os.makedirs(os.path.join(dest, p), exist_ok=True)
    for ln in links:
        path = os.path.join(dest, ln["p"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.lexists(path):
            os.symlink(ln["to"], path)
    return {"files": len(files), "bytes": need, "dest": dest}


def prove(a):
    """A copy is good when it can be brought back: every database is rebuilt, opened, checked and counted against what the original said, every JSON
    parses, and every piece is read back and matches its name. One file at a time, so it needs little room and little memory."""
    d, files, _, _ = find(a)
    path = os.path.join(os.path.expanduser(a["store"]), "lists", a["app"], a["stamp"] + ".json")
    work = os.path.join(os.path.expanduser(a["store"]), "proof-" + a["app"])
    shutil.rmtree(work, ignore_errors=True)
    before = (load(os.path.join(os.path.dirname(path), a["since"] + ".json")) or {}) if a.get("since") else {}
    known = {n for f in before.get("files", []) for n in f["pieces"]} if (before.get("proof") or {}).get("ok") else set()   # read back the night they came
    read, wrong, dbs, rows, t0 = set(), [], 0, 0, time.monotonic()
    try:
        for f in files:
            try:
                if f.get("db"):
                    tmp = os.path.join(work, "one.db")
                    put(a["store"], f, tmp)
                    now = describe(tmp)
                    os.remove(tmp)
                    dbs, rows = dbs + 1, rows + sum(now["tables"].values())
                    if f["db"]["sound"] and (not now["sound"] or now["tables"] != f["db"]["tables"]):
                        wrong.append({"p": f["p"], "error": now["error"] or "it does not count the same rows"})
                    continue
                if f["p"].endswith(".json") and f["size"] < 64 * 10**6 and not f["p"].startswith("venv/"):
                    text = b"".join(piece(a["store"], n) for n in f["pieces"])
                    if f["size"]:
                        json.loads(text.decode("utf-8-sig"))
                    continue
                for n in f["pieces"]:
                    if n not in read and n not in known:
                        piece(a["store"], n)
                        read.add(n)
            except Damaged as exc:
                wrong.append({"p": f["p"], "error": f"piece {exc.args[0][:12]}: {exc.args[1]}"[:200]})
                if os.path.exists(blob(a["store"], exc.args[0])):
                    os.remove(blob(a["store"], exc.args[0]))   # the next copy sends it again if the original still has it
            except ValueError:
                continue                                     # a JSON the app itself left half written: it came back byte by byte
            except OSError as exc:
                wrong.append({"p": f["p"], "error": f"{type(exc).__name__}: {exc}"[:200]})
    finally:
        shutil.rmtree(work, ignore_errors=True)
    d["proof"] = {"ok": not wrong, "at": time.time(), "dbs": dbs, "rows": rows, "files": len(files), "wrong": wrong[:20], "seconds": round(time.monotonic() - t0, 1),
                  **({"boot": d["proof"]["boot"]} if (d.get("proof") or {}).get("boot") else {})}
    dump(path, d)
    return d["proof"]


def alone(dest, name):
    """How to start a process here with no way out, only its own loopback: a network namespace, or a container with nothing in it that sees
    this machine's programs read only. None when neither can be had."""
    try:
        if subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=10).returncode == 0:
            return ["unshare", "-rn"]
        image = "prometheus-house-empty"
        if subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=30).returncode:
            if subprocess.run("tar -c -T /dev/null | docker import - " + image, shell=True, capture_output=True, timeout=60).returncode:
                return None
    except (OSError, subprocess.SubprocessError):
        return None
    home = os.path.expanduser("~")
    seen = [p for p in ("/usr", "/bin", "/lib", "/lib64", "/sbin", "/opt", "/etc/ld.so.cache", "/etc/passwd", "/etc/group", "/etc/ssl", "/etc/alternatives", "/etc/localtime", "/etc/mime.types", home) if os.path.exists(p)]
    return ["docker", "run", "--rm", "--name", name, "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--tmpfs", "/tmp",
            *[x for p in seen for x in ("-v", f"{p}:{p}:ro")], "-v", f"{dest}:{dest}", "-w", dest, "-e", "HOME=" + home, "-e", "PATH=" + os.environ.get("PATH", "/usr/bin:/bin"), image]


def boot(a):
    """The app itself, started with what came back. It runs in a network of its own with nothing but loopback: it cannot read mail, send a
    message or call another app, however real its data is."""
    if not a.get("inside"):
        free = int(re.search(r"MemAvailable:\s+(\d+)", open("/proc/meminfo").read()).group(1)) * 1024
        if free < float(a.get("memory", 8e9)):
            return {"ok": None, "why": "memory", "available": free}
        dest, name = os.path.join(os.path.expanduser(a["store"]), "boot-" + a["app"]), "prometheus-house-boot-" + a["app"]
        how = alone(dest, name)
        if not how:
            return {"ok": None, "why": "network"}
        shutil.rmtree(dest, ignore_errors=True)
        try:
            rebuild({**a, "dest": dest})
            r = subprocess.run([*how, sys.executable, os.path.abspath(__file__), json.dumps({**a, "op": "boot", "inside": True, "dest": dest})],
                               capture_output=True, text=True, timeout=float(a.get("seconds", 180)) + 60)
            said = json.loads((r.stdout.strip().splitlines() or ["{}"])[-1] or "{}") or {"ok": None, "why": "start", "log": r.stderr[-600:]}
        finally:
            if how[0] == "docker":                               # left behind if the time ran out
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
            shutil.rmtree(dest, ignore_errors=True)
        path = os.path.join(os.path.expanduser(a["store"]), "lists", a["app"], a["stamp"] + ".json")
        d = load(path)
        d["proof"] = {**(d.get("proof") or {}), "boot": {**said, "at": time.time()}}
        dump(path, d)
        return said
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:  # the loopback of a new network is born off
            fcntl.ioctl(s, 0x8914, struct.pack("16sh", b"lo", 1))     # SIOCSIFFLAGS, IFF_UP
    except PermissionError:                                          # a container's is on already
        pass
    ways = open("/proc/net/route").read().splitlines()[1:]
    if os.path.exists("/proc/net/ipv6_route"):
        ways += [ln for ln in open("/proc/net/ipv6_route").read().splitlines() if ln.split()[-1] != "lo"]
    if ways:                                                         # never with real data and a way out
        return {"ok": None, "why": "network"}
    dest, port = a["dest"], int(a["port"])
    env = {**os.environ, "HOME": os.path.join(dest, ".home"), "HOARD_HUB_URL": "http://127.0.0.1:9", "HOARD_FAUSTUS_URL": "http://127.0.0.1:9", "FAUSTUS_SAFE_MODE": "1", "PYTHONUNBUFFERED": "1",
           "HOARD_NO_BROWSER": "1", **{k: v.replace(a["was"], dest) for k, v in (a.get("env") or {}).items()}}
    os.makedirs(env["HOME"], exist_ok=True)
    cmd = [x.replace(a["was"], dest) for x in a["cmd"]]
    log = open(os.path.join(dest, ".boot.log"), "wb")
    t0 = time.monotonic()
    p = subprocess.Popen(cmd, cwd=dest, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    ok = None
    try:
        while time.monotonic() - t0 < float(a.get("seconds", 180)) and p.poll() is None and ok is None:
            time.sleep(1)
            try:
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                    ok = r.status == 200
            except OSError:
                pass
    finally:
        try:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait(20)
        except (OSError, subprocess.SubprocessError):
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
    tail = open(os.path.join(dest, ".boot.log"), encoding="utf-8", errors="replace").read()[-600:]
    return {"ok": bool(ok), "seconds": round(time.monotonic() - t0, 1), **({} if ok else {"log": tail})}


def prune(a):
    """Keep the newest ``keep`` copies of each app, and besides them the newest one that was proved and had nothing damaged; drop the pieces nobody names any more."""
    store, keep = os.path.expanduser(a["store"]), max(1, int(a.get("keep", 7)))
    by = {}
    for app, stamp, path in lists(store):
        by.setdefault(app, []).append((stamp, path))
    gone = []
    for app, rows in by.items():
        rows.sort(reverse=True)
        good = next((s for s, d in ((s, load(p) or {}) for s, p in rows) if (d.get("proof") or {}).get("ok") and not hurt(d)), None)
        for i, (stamp, path) in enumerate(rows):
            if i >= keep and stamp != good:
                os.remove(path)
                gone.append(f"{app}/{stamp}")
    used = {n for _, _, path in lists(store) for f in (load(path) or {}).get("files", []) for n in f["pieces"]}
    freed, edge = 0, time.time() - 3600
    for sub in os.listdir(os.path.join(store, "pieces")) if os.path.isdir(os.path.join(store, "pieces")) else []:
        for n in os.listdir(os.path.join(store, "pieces", sub)):
            path = os.path.join(store, "pieces", sub, n)
            if n not in used and os.path.getmtime(path) < edge:      # a copy under way may have just left it
                freed += os.path.getsize(path)
                os.remove(path)
    return {"removed": gone, "freed": freed}


def listing(a):
    store = os.path.expanduser(a["store"])
    rows = [head_of(*r) for r in lists(store)]
    total = sum(e.stat().st_size for sub in os.scandir(os.path.join(store, "pieces")) for e in os.scandir(sub.path)) if os.path.isdir(os.path.join(store, "pieces")) else 0
    return {"copies": sorted(rows, key=lambda r: (r["app"], r["stamp"]), reverse=True), "bytes": total}


# ----------------------------------------------------------------------------------------------- back home
def swap(a):
    """Put what came back in its place. What was there stays beside it with the hour, so it can be undone. The app must be stopped."""
    root, new, tag = os.path.expanduser(a["root"]), os.path.expanduser(a["new"]), a["tag"]
    lack = [rel for rel in a["parts"] if not os.path.lexists(os.path.join(new, rel))]
    if lack:
        raise ValueError(f"{', '.join(lack)} did not come back")
    done = []
    try:
        for rel in a["parts"]:
            here = os.path.join(root, rel)
            aside, d = f"{here}.antes-{tag}", {"p": rel, "tails": []}
            d["aside"] = os.path.relpath(aside, root)
            done.append(d)
            for tail in ("", "-wal", "-shm", "-journal"):    # a database goes with its own journal, or it would be read with somebody else's
                if os.path.lexists(here + tail):
                    os.rename(here + tail, aside + tail)
                    d["tails"].append(tail)
            os.makedirs(os.path.dirname(here), exist_ok=True)
            shutil.move(os.path.join(new, rel), here)
    except OSError:
        unswap({"root": a["root"], "tag": tag, "done": done})
        raise
    if a.get("caches"):                                      # what the copy leaves out on purpose is still good: it comes along
        for d in done:
            aside, here = os.path.join(root, d["aside"]), os.path.join(root, d["p"])
            for base, dirs, _names in os.walk(aside) if os.path.isdir(aside) else []:
                for n in list(dirs):
                    if left_out(os.path.join(d["p"], os.path.relpath(os.path.join(base, n), aside))):
                        dirs.remove(n)
                        to = os.path.join(here, os.path.relpath(os.path.join(base, n), aside))
                        if not os.path.lexists(to) and os.path.isdir(os.path.dirname(to)):
                            shutil.copytree(os.path.join(base, n), to, symlinks=True, ignore_dangling_symlinks=True)
    return {"done": done}


def unswap(a):
    root, tag = os.path.expanduser(a["root"]), a["tag"]
    for d in reversed(a["done"]):
        here, aside = os.path.join(root, d["p"]), os.path.join(root, d["aside"])
        for tail in ("", "-wal", "-shm", "-journal"):
            if os.path.lexists(here + tail):
                os.rename(here + tail, f"{here}.copia-{tag}{tail}")
        for tail in d["tails"]:
            os.rename(aside + tail, here + tail)
    return {"ok": True}


def drop(a):
    """Only folders of this program: the stage, a rebuilt copy or what was set aside by a swap."""
    path = os.path.realpath(os.path.expanduser(a["path"]))
    if not (path.startswith(os.path.realpath(PLACE) + os.sep) or re.search(r"\.(antes|copia)-\d{8}-\d{6}$", path)):
        raise ValueError("that is not mine to delete")
    shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else os.path.exists(path) and os.remove(path)
    return {"ok": not os.path.exists(path)}


OPS = {f.__name__: f for f in (scan, again, wants, send, missing, receive, commit, rebuild, prove, boot, prune, swap, unswap, drop)}
OPS["list"] = listing

if __name__ == "__main__":
    args = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    try:
        os.nice(int(args.get("nice", 15)))
    except OSError:
        pass
    try:
        result = OPS[args["op"]](args)
        if result is not None:
            print(json.dumps(result))
    except Exception as exc:  # noqa: BLE001 - the app reads the reason
        exc = ValueError(f"piece {exc.args[0][:12]}: {exc.args[1]}") if isinstance(exc, Damaged) else exc
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"[:400], "code": "remote_failed"}), file=sys.stdout if args.get("op") not in ("send",) else sys.stderr)
        sys.exit(1)
