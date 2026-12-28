# prometheus:workshop
"""The workshop folder of a Spark (``~/work``): what runs inside it now, the version of its tools, a notice for whoever works there,
stopping what is left, giving the memory back, and the doorbell that answers on the model's port while the model is unloaded.
Only processes that live in that folder are ever listed or stopped."""
import json, os, re, shutil, signal, subprocess, sys, time

ARGS = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
ROOT = os.path.realpath(os.path.expanduser(ARGS.get("root", "~/work")))
STATE = os.path.join(ROOT, ".taller.json")
NOTICE = os.path.join(ROOT, ".aviso.json")
BELL = os.path.join(os.path.expanduser(ARGS.get("remote_dir", "~/sparks")), "workshop")
HZ = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def read(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return default


def load(path):
    try:
        return json.loads(read(path) or "null")
    except ValueError:
        return None


def link(path):
    try:
        return os.readlink(path)
    except OSError:
        return ""


def ancestors():
    out, pid = set(), os.getpid()
    while pid > 1:
        out.add(pid)
        stat = read(f"/proc/{pid}/stat").rsplit(")", 1)[-1].split()
        pid = int(stat[1]) if len(stat) > 1 else 0
    return out


def place(path):
    """(kind, name) of the part of the workshop a path belongs to; None when it is outside."""
    if not path.startswith(ROOT + "/"):
        return None
    parts = path[len(ROOT) + 1:].split("/")
    if len(parts) > 1 and parts[0] in ("src", "jobs", "tmp"):
        return {"src": "copy", "jobs": "task", "tmp": "folder"}[parts[0]], parts[1]
    return "", parts[0]


def service(pid):
    """The service of the machine a process belongs to; empty for what somebody left running by hand or the workshop started itself."""
    unit = read(f"/proc/{pid}/cgroup").strip().rsplit("/", 1)[-1]
    return unit if unit.endswith(".service") and not re.match(r"(user@|run-|taller)", unit) else ""


def contained(pid):
    """The task whose folder a container carries: its processes hang from the machine's own service, far from whoever asked for them, and
    only what they have mounted tells whose they are. With the folders of several, the newest: the others are what it works from."""
    if not re.search(r"docker|libpod|containerd", read(f"/proc/{pid}/cgroup")):
        return None
    jobs = os.path.join(ROOT, "jobs") + "/"
    ids = {cols[3][len(jobs):].split("/")[0] for cols in (ln.split() for ln in read(f"/proc/{pid}/mountinfo").splitlines()) if len(cols) > 4 and cols[3].startswith(jobs)}
    return ("task", max(ids)) if ids else None


def mine():
    """pid -> process of every process that lives in the workshop: by its folder, its program, a path in its command or, in a container, the
    folder of a task it carries. A service of the machine is never one of them, not even when it runs with a tool of this folder: that is
    what the house lives on."""
    skip, rows = ancestors(), {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) in skip:
            continue
        pid = int(entry)
        argv = [a for a in read(f"/proc/{pid}/cmdline").split("\0") if a]
        if not argv:
            continue
        if len(argv) == 1 and " -" in argv[0]:              # a browser writes its whole command as one word
            argv = argv[0].split(" ")
        spots = [place(link(f"/proc/{pid}/cwd"))] + [place(a.split("=", 1)[-1] if a.startswith("--") else a) for a in argv] + [place(link(f"/proc/{pid}/exe"))]
        spots = [s for s in spots if s] or [s for s in [contained(pid)] if s]
        if not spots or service(pid):
            continue
        kind, name = next((s for s in spots if s[0]), ("", ""))
        stat = read(f"/proc/{pid}/stat").rsplit(")", 1)[-1].split()
        if len(stat) < 22:
            continue
        rows[pid] = {"kind": kind or "other", "name": name or os.path.basename(argv[0]), "argv": argv, "ppid": int(stat[1]),
                     "ticks": int(stat[11]) + int(stat[12]), "started": int(stat[19]) / HZ, "rss": int(stat[21]) * PAGE}
    for pid, row in rows.items():                       # what a copy or a task started is part of it, wherever it works
        up, seen = pid, set()
        while up in rows and up not in seen:
            seen.add(up)
            if any(a.endswith("/provision.sh") for a in rows[up]["argv"]):
                row["kind"], row["name"] = "other", "provision"
                break
            if row["kind"] == "other" and rows[up]["kind"] in ("copy", "task"):
                row["kind"], row["name"] = rows[up]["kind"], rows[up]["name"]
            up = rows[up]["ppid"]
    return rows


def words(argv):
    """The command as a person would say it: without the interpreter's path nor its switches."""
    parts = [os.path.basename(a) if a.startswith("/") else a for a in argv]
    if len(parts) > 1 and re.match(r"(python|node|bash|sh|uv|npm|npx)", parts[0]):
        rest = [p for p in parts[1:] if not p.startswith("-") or p == "-m"]
        parts = rest or parts
    return " ".join(p for p in parts if p != "-m")[:160]


def gpu_mb():
    out = {}
    try:
        text = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=6).stdout
    except Exception:
        return out
    for line in text.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) == 2 and p[0].isdigit() and p[1].isdigit():
            out[int(p[0])] = int(p[1])
    return out


def ports():
    out = {}
    try:
        text = subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return out
    for line in text.splitlines():
        cols = line.split()
        if len(cols) < 5:
            continue
        port = cols[3].rsplit(":", 1)[-1]
        for pid in re.findall(r"pid=(\d+)", line):
            if port.isdigit():
                out.setdefault(int(pid), set()).add(int(port))
    return out


def look():
    first = mine()
    time.sleep(0.4)
    second = mine()
    boot = time.time() - float((read("/proc/uptime").split() or ["0"])[0])
    gpu, listening, groups = gpu_mb(), ports(), {}
    for pid, row in second.items():
        g = groups.setdefault((row["kind"], row["name"]), {"kind": row["kind"], "name": row["name"], "processes": 0, "cpu": 0.0, "rss": 0,
                                                           "gpu_mb": 0, "ports": set(), "started": None, "commands": {}})
        g["processes"] += 1
        g["rss"] += row["rss"]
        g["gpu_mb"] += gpu.get(pid, 0)
        g["ports"] |= listening.get(pid, set())
        used = (row["ticks"] - first[pid]["ticks"]) / HZ / 0.4 * 100 if pid in first else 0.0
        g["cpu"] += used
        since = boot + row["started"]
        g["started"] = since if g["started"] is None else min(g["started"], since)
        text = words(row["argv"])
        g["commands"][text] = max(g["commands"].get(text, 0), row["rss"] + int(used * 1e7) + gpu.get(pid, 0) * 2**20)
    uses = []
    for g in groups.values():
        best = sorted(g["commands"].items(), key=lambda kv: -kv[1])
        uses.append({**g, "cpu": round(g["cpu"], 1), "ports": sorted(g["ports"])[:20], "started": round(g["started"], 1),
                     "commands": [c for c, _ in best[:3]]})
    uses.sort(key=lambda g: (-g["gpu_mb"], -g["cpu"], -g["rss"]))
    env = os.path.isfile(os.path.join(ROOT, "env.sh"))
    copies = []
    src = os.path.join(ROOT, "src")
    if os.path.isdir(src):
        for name in sorted(os.listdir(src)):
            path = os.path.join(src, name)
            if os.path.isdir(path):
                copies.append({"name": name, "changed": round(max(os.stat(path).st_mtime, _mtime(os.path.join(path, ".git", "logs", "HEAD"))), 0)})
    try:
        disk = shutil.disk_usage(ROOT if os.path.isdir(ROOT) else os.path.expanduser("~"))
        disk = {"total": disk.total, "free": disk.free}
    except OSError:
        disk = None
    return {"root": ROOT, "exists": env, "state": load(STATE) or {}, "uses": uses, "copies": copies, "disk": disk,
            "notice": load(NOTICE), "bell": bell_state(), "guard": guard_state(), "available": available(), "time": time.time()}


def _mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0


def available():
    for line in read("/proc/meminfo").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    return 0


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return read(f"/proc/{pid}/stat").rsplit(")", 1)[-1].split()[:1] != ["Z"]


def stop():
    """End what lives in the workshop: asked first (TERM), then forced. ``names`` limits it to those copies, tasks or folders."""
    names, keep = set(ARGS.get("names") or []), set(ARGS.get("keep") or [])
    rows = {pid: r for pid, r in mine().items() if (not names or r["name"] in names) and r["name"] not in keep}
    for pid in rows:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + float(ARGS.get("wait_s", 8))
    while time.time() < deadline and any(alive(p) for p in rows):
        time.sleep(0.3)
    forced = [p for p in rows if alive(p)]
    for pid in forced:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    time.sleep(0.5 if forced else 0)
    left = [p for p in rows if alive(p)]
    return {"stopped": len(rows) - len(left), "forced": len(forced),
            "left": [{"pid": p, "name": rows[p]["name"], "command": words(rows[p]["argv"])} for p in left],
            "names": sorted({r["name"] for r in rows.values()}), "available": available()}


def free():
    """Give back the memory of the disk cache and join it again: a long day of work leaves it in small pieces and a model loads slowly."""
    os.sync()
    done = []
    for path, value in (("/proc/sys/vm/drop_caches", "3"), ("/proc/sys/vm/compact_memory", "1")):
        try:
            res = subprocess.run(["sudo", "-n", "tee", path], input=value, capture_output=True, text=True, timeout=60)
            done.append(res.returncode == 0)
        except Exception:
            done.append(False)
    top = []
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            argv = [a for a in read(f"/proc/{entry}/cmdline").split("\0") if a]
            stat = read(f"/proc/{entry}/stat").rsplit(")", 1)[-1].split()
            if argv and len(stat) > 21:
                top.append((int(stat[21]) * PAGE, int(entry), words(argv)))
    top.sort(reverse=True)
    return {"available": available(), "cache": all(done), "top": [{"rss": r, "pid": p, "command": c} for r, p, c in top[:5]]}


def gpu_cap():
    """Hold the GPU clock under a ceiling: without one, its peaks of power switch these machines off. A machine that already has a service
    of its own for it keeps that one, and nobody takes the ceiling away from here."""
    mhz = int(ARGS["mhz"])
    units = subprocess.run(["systemctl", "list-units", "--type=service", "--all", "--plain", "--no-legend", "*clock*"], capture_output=True, text=True, timeout=15).stdout
    own = next((ln.split()[0] for ln in units.splitlines() if re.match(r"(gpu|nvidia)-clock\S*\.service\s+loaded\s+active", ln.strip())), "")
    try:
        now = int(float(subprocess.run(["nvidia-smi", "--query-gpu=clocks.gr", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=15).stdout.split()[0]))
    except Exception:
        now = None
    if own and (now is None or now <= mhz + 60):
        return {"ok": True, "mhz": mhz, "own": own, "now": now}
    res = subprocess.run(["sudo", "-n", "nvidia-smi", "-lgc", f"300,{mhz}"], capture_output=True, text=True, timeout=20)     # no service, or one whose ceiling somebody took away
    return {"ok": res.returncode == 0, "mhz": mhz, "now": now, "said": (res.stdout + res.stderr).strip()[-200:]}


# ------------------------------------------------------------------------------------------------ the guard against the heat
UNIT, GUARD = "taller-guard", os.path.join(BELL, "guard.json")


def guard_state():
    data = load(GUARD) or {}
    return {**data, "up": bool(data) and time.time() - float(data.get("at") or 0) < 15}


def guard_stop():
    res = subprocess.run(["sudo", "-n", "systemctl", "stop", UNIT], capture_output=True, text=True, timeout=30)
    end = time.time() + 8
    while time.time() < end and os.path.exists(GUARD) and guard_state()["up"]:
        time.sleep(0.2)
    return {"up": False, "ok": res.returncode in (0, 5)}


def cores_now():
    """The limit of cores the person's processes have now; None when there is none."""
    text = subprocess.run(["systemctl", "show", f"user-{os.getuid()}.slice", "-p", "CPUQuotaPerSecUSec"], capture_output=True, text=True, timeout=10).stdout.strip()
    m = re.search(r"=(?:(\d+)min)?\s*(?:([\d.]+)s)?\s*(?:([\d.]+)ms)?$", text)
    return (int(m[1] or 0) * 60 + float(m[2] or 0) + float(m[3] or 0) / 1000 or None) if m else None


def guard_start():
    """``guard.py`` as a service of the system: it lives outside the cores it hands out, and comes back if it dies."""
    guard_stop()
    os.makedirs(BELL, exist_ok=True)
    code, conf = os.path.join(BELL, "guard.py"), os.path.join(BELL, "guard-config.json")
    with open(code, "w", encoding="utf-8") as fh:
        fh.write(ARGS["code"])
    with open(conf, "w", encoding="utf-8") as fh:
        json.dump({**ARGS["config"], "root": ROOT, "state": GUARD, "uid": os.getuid(), "had": cores_now()}, fh)
    res = subprocess.run(["sudo", "-n", "systemd-run", f"--unit={UNIT}", "--collect", "-p", "Restart=always", "-p", "RestartSec=2", "/usr/bin/python3", code, conf],
                         capture_output=True, text=True, timeout=30)
    end = time.time() + 12
    while res.returncode == 0 and time.time() < end:
        if guard_state()["up"]:
            return guard_state()
        time.sleep(0.3)
    return {"up": False, "error": (res.stderr or res.stdout or "it did not start").strip()[-300:]}


# ------------------------------------------------------------------------------------------------ the doorbell
def bell_state():
    data = load(os.path.join(BELL, "doorbell.json")) or {}
    pid = int(data.get("pid") or 0)
    up = bool(pid) and alive(pid) and "doorbell.py" in read(f"/proc/{pid}/cmdline")
    return {**data, "up": up} if data else {"up": False}


def bell_stop():
    now = bell_state()
    if now.get("up"):
        os.kill(int(now["pid"]), signal.SIGTERM)
        end = time.time() + 5
        while time.time() < end and alive(int(now["pid"])):
            time.sleep(0.1)
        if alive(int(now["pid"])):
            os.kill(int(now["pid"]), signal.SIGKILL)
    return {"up": False, "asked": now.get("asked", 0)}


def bell_start():
    bell_stop()
    os.makedirs(BELL, exist_ok=True)
    code = os.path.join(BELL, "doorbell.py")
    with open(code, "w", encoding="utf-8") as fh:
        fh.write(ARGS["code"])
    with open(os.path.join(BELL, "message.json"), "w", encoding="utf-8") as fh:
        json.dump(ARGS.get("message") or {}, fh, ensure_ascii=False)
    try:
        os.unlink(os.path.join(BELL, "doorbell.json"))
    except OSError:
        pass
    with open(os.path.join(BELL, "doorbell.log"), "ab") as log:
        subprocess.Popen([sys.executable, code, str(int(ARGS["port"])), BELL], stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    for _ in range(20):
        time.sleep(0.15)
        if bell_state().get("up"):
            return bell_state()
    return {"up": False, "error": read(os.path.join(BELL, "doorbell.log"))[-300:]}


def bell_message():
    os.makedirs(BELL, exist_ok=True)
    with open(os.path.join(BELL, "message.json"), "w", encoding="utf-8") as fh:
        json.dump(ARGS.get("message") or {}, fh, ensure_ascii=False)
    return bell_state()


def notice():
    if ARGS.get("notice"):
        os.makedirs(ROOT, exist_ok=True)
        with open(NOTICE, "w", encoding="utf-8") as fh:
            json.dump(ARGS["notice"], fh, ensure_ascii=False)
    elif os.path.exists(NOTICE):
        os.unlink(NOTICE)
    return {"notice": load(NOTICE)}


def outputs():
    """The files a task left in its ``out`` folder."""
    base = os.path.join(ROOT, "jobs", ARGS["task"], "out")
    files = []
    for folder, _dirs, names in os.walk(base):
        for name in sorted(names):
            path = os.path.join(folder, name)
            try:
                files.append({"name": os.path.relpath(path, base), "path": path, "size": os.path.getsize(path)})
            except OSError:                              # a link to a folder that only its container had: there is no file to give
                pass
    return {"files": files[:400], "result": load(os.path.join(ROOT, "jobs", ARGS["task"], "result.json"))}


OPS = {"look": look, "stop": stop, "free": free, "notice": notice, "outputs": outputs, "gpu_cap": gpu_cap, "guard_start": guard_start, "guard_stop": guard_stop, "bell_start": bell_start, "bell_stop": bell_stop,
       "bell_message": bell_message}
try:
    print(json.dumps(OPS[ARGS.get("op", "look")]()))
except Exception as exc:
    print(json.dumps({"error": f"{type(exc).__name__}: {exc}", "code": "remote_failed"}))
