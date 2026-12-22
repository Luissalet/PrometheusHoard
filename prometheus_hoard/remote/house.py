# prometheus:house
"""What a Spark that nobody looks after says about itself, and the few things that put it right.

``look``    boot, clock, disks, heat of every sensor, memory, the family's services (asked for real, not only "the port is open"),
            the way out to the internet and the private address with its certificate.
``mend``    one repair: restart or start a service of the family, give memory back, bring the private address up again.
``clean``   what can be thrown away without losing anything (builds, dangling images, old logs); with ``do`` it is thrown away.
``sizes``   the biggest folders under the home, to say later what has grown.
``pulse``   leaves the sign of life the lookout of this Spark watches.

Only services whose unit says "(Hoard Hub placement)" or that start with ``hoard-`` are ever touched."""
import json, os, re, shutil, socket, ssl, subprocess, sys, time, urllib.error, urllib.request

ARGS = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
HOME = os.path.expanduser("~")
UNITS = os.path.join(HOME, ".config", "systemd", "user")
TRIP = os.path.join(HOME, "hoard-travel")
PLACE = os.path.join(HOME, ".local", "share", "prometheus-house")
MARK = "(Hoard Hub placement)"
FIELDS = ("ActiveState", "SubState", "Result", "NRestarts", "MainPID", "MemoryCurrent", "MemorySwapCurrent", "ExecMainStatus", "ActiveEnterTimestamp",
          "InactiveEnterTimestamp", "UnitFileState", "ControlGroup", "WorkingDirectory", "MemoryMax")
ENV = {**os.environ, "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "LC_ALL": "C"}


def sh(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=ENV, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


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


def write(path, value, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(value, fh)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


# -------------------------------------------------------------------------------------------------------- the machine
def disks():
    out, seen = [], set()
    for path in ["/", HOME, *ARGS.get("paths", [])]:
        path = os.path.expanduser(path)
        try:
            dev, st = os.stat(path).st_dev, os.statvfs(path)
        except OSError:
            continue
        if dev in seen:
            continue
        seen.add(dev)
        out.append({"path": path, "total": st.f_blocks * st.f_frsize, "free": st.f_bavail * st.f_frsize, "files_free": st.f_favail, "files": st.f_files,
                    "read_only": bool(st.f_flag & os.ST_RDONLY)})
    return out


def hottest():
    best = None
    base = "/sys/class/thermal"
    for zone in os.listdir(base) if os.path.isdir(base) else []:
        raw = read(f"{base}/{zone}/temp").strip()
        if raw.lstrip("-").isdigit() and 0 < int(raw) < 150000:
            c = int(raw) / 1000
            if best is None or c > best["temp_c"]:
                best = {"temp_c": round(c, 1), "sensor": read(f"{base}/{zone}/type").strip()}
    return best


def cool():
    """What the brake of this Spark says of itself (house/cool.py); None when it is not installed, ``alive`` False when it has stopped."""
    st = load(os.path.join(PLACE, "cool-state.json"))
    if not isinstance(st, dict) or not os.path.exists(os.path.join(PLACE, "cool.json")):
        return None
    return {k: st.get(k) for k in ("level", "board_c", "gpu_c", "gpu_mhz", "cpu_share", "clocks", "since", "last", "peak_c", "at")} | {"paused": len(st.get("paused") or []), "alive": time.time() - (st.get("at") or 0) < 90}


def memory():
    rows = dict(re.findall(r"^(\w+):\s+(\d+) kB", read("/proc/meminfo"), re.M))
    get = lambda k: int(rows.get(k, 0)) * 1024  # noqa: E731
    return {"total": get("MemTotal"), "available": get("MemAvailable"), "swap_total": get("SwapTotal"), "swap_free": get("SwapFree")}


def clock():
    rc, out, _ = sh(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], 8)
    return {"now": time.time(), "synced": out.strip() == "yes" if rc == 0 else None}


def last_end(boot_id):
    """How the previous boot ended: a journal that closes with a shutdown was ordered; one that stops short was a cut or a hang."""
    rc, out, _ = sh(["journalctl", "-b", "-1", "-n", "60", "-o", "short-unix", "--no-pager", "-q"], 15)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if rc or not lines:
        return None
    ordered = any(re.search(r"Reached target.*(Shutdown|Power-Off|Reboot|System Power Off|System Reboot)|systemd-shutdown|Journal stopped", ln) for ln in lines)
    stamp = lines[-1].split()[0]
    return {"ordered": ordered, "at": float(stamp) if re.fullmatch(r"\d+\.\d+", stamp) else None}


# -------------------------------------------------------------------------------------------------------- the services
def units():
    rows = {}
    for folder in (UNITS,):
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if name.endswith(".service") and (name.startswith("hoard-") or MARK in read(os.path.join(folder, name))):
                rows[name[:-8]] = {}
    for name in rows:
        rc, out, _ = sh(["systemctl", "--user", "show", name + ".service", "-p", ",".join(FIELDS), "--timestamp=unix"], 10)
        if rc:                                              # an older systemd without --timestamp=unix
            rc, out, _ = sh(["systemctl", "--user", "show", name + ".service", "-p", ",".join(FIELDS)], 10)
        got = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
        num = lambda k: int(got[k]) if got.get(k, "").isdigit() and int(got[k]) < 2**62 else None  # noqa: E731
        when = lambda k: float(got[k][1:]) if re.fullmatch(r"@\d+", got.get(k, "")) else None  # noqa: E731
        text = read(os.path.join(UNITS, name + ".service"))
        rows[name] = {"title": re.sub(r"\s*\(Hoard Hub placement\)", "", (re.search(r"^Description=(.*)$", text, re.M) or [0, name])[1]).strip(),
                      "cmd": (re.search(r"^ExecStart=(.*)$", text, re.M) or [0, ""])[1].split(), "env": dict(re.findall(r"^Environment=(\w+)=(.*)$", text, re.M)),
                      "state": got.get("ActiveState", ""), "sub": got.get("SubState", ""), "result": got.get("Result", ""), "restarts": num("NRestarts") or 0,
                      "pid": num("MainPID"), "memory": num("MemoryCurrent"), "swap": num("MemorySwapCurrent"), "memory_max": num("MemoryMax"),
                      "exit": num("ExecMainStatus"), "since": when("ActiveEnterTimestamp"), "stopped": when("InactiveEnterTimestamp"),
                      "enabled": got.get("UnitFileState", ""), "folder": got.get("WorkingDirectory", "").lstrip("!-"), "cgroup": got.get("ControlGroup", "")}
    return rows


def ports_of(cgroup):
    """TCP ports that the processes of a service listen on, the lowest first."""
    pids = [p for root, _d, names in os.walk("/sys/fs/cgroup" + cgroup) if "cgroup.procs" in names
            for p in read(os.path.join(root, "cgroup.procs")).split()] if cgroup and cgroup != "/" else []
    inodes = set()
    for pid in pids[:200]:
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                link = os.readlink(f"/proc/{pid}/fd/{fd}")
                if link.startswith("socket:["):
                    inodes.add(link[8:-1])
        except OSError:
            continue
    out = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        for ln in read(table).splitlines()[1:]:
            p = ln.split()
            if len(p) > 9 and p[3] == "0A" and p[9] in inodes:
                out.add(int(p[1].rsplit(":", 1)[1], 16))
    return sorted(out)


def ask(url, timeout, passive=True):
    """One GET to an app of this machine: status, milliseconds and what it says."""
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers={"Accept": "application/json, text/html", **({"X-Hoard-Passive": "1"} if passive else {})})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
            body, code = r.read(200_000), r.status
    except urllib.error.HTTPError as exc:
        body, code = exc.read(20_000), exc.code
    except Exception as exc:  # noqa: BLE001 - every failure is an answer here
        return {"code": 0, "ms": round((time.monotonic() - t0) * 1000), "error": f"{type(exc).__name__}: {exc}"[:200]}
    out = {"code": code, "ms": round((time.monotonic() - t0) * 1000), "bytes": len(body)}
    try:
        said = json.loads(body)
        out["json"] = {k: v for k, v in said.items() if isinstance(v, (str, int, float, bool)) or k in ("modules", "checks")} if isinstance(said, dict) else None
    except ValueError:
        out["json"] = None
    return out


def services(known, deep):
    """Every service of the family with its answer. ``deep`` also asks for its page and its own readiness, which read its data."""
    timeout = float(ARGS.get("timeout", 10))
    out = []
    for name, row in units().items():
        row["id"] = name
        listening = ports_of(row["cgroup"]) if row["state"] == "active" else []
        port = known.get(name) or {}
        port = port.get("port") if port.get("port") in listening or not listening else None
        health = None
        # The port known first, then the rest: a service with several (a page and a socket of its own) may have been met while only the other one was up.
        for candidate in [port, *(p for p in listening if p != port)][:5] if port else listening[:4]:
            got = ask(f"http://127.0.0.1:{candidate}/api/health", timeout)
            if health is None or (got["code"] == 200 and got.get("json")):
                health, port = got, candidate
            if got["code"] == 200 and got.get("json"):
                break
        row.update(port=port, health=health)
        row.pop("cgroup")
        if deep and port and health and health["code"] == 200:
            row["page"] = ask(f"http://127.0.0.1:{port}/", timeout)
            ready = ask(f"http://127.0.0.1:{port}/api/ready", timeout)
            if ready.get("json"):                           # an app without that route answers its page or a 404
                row["ready"] = ready
        if row["state"] != "active" or row["sub"] == "auto-restart" or (row["restarts"] and time.time() - (row["since"] or 0) < 900):
            row["why"] = why(name)
        out.append(row)
    return out


CAUSES = (("memory", r"oom-kill|Out of memory|MemoryError|Killed process"), ("disk", r"No space left on device|database or disk is full|ENOSPC"),
          ("damaged", r"database disk image is malformed|file is not a database|file is encrypted or is not a database"),
          ("port", r"Address already in use|errno 98"), ("missing", r"ModuleNotFoundError|ImportError|No such file or directory: .*venv"))


def why(name):
    """The last thing a service said before falling, and which of the known causes it is. Only its last run counts: what an earlier one died of may be mended."""
    _, out, _ = sh(["journalctl", "--user", "-u", name + ".service", "-n", "120", "--since", "-30min", "-o", "cat", "--no-pager", "-q"], 15)
    systemd = re.compile(rf"{re.escape(name)}\.service: |(Start|Stopp)(ed|ing) ")
    runs = [[]]
    for ln in (ln.strip() for ln in out.splitlines() if ln.strip()):
        if ln.startswith("Started "):
            runs.append([])
        runs[-1].append(ln)
    lines = next((r for r in reversed(runs) if any(not systemd.match(ln) or "exited" in ln or "Failed" in ln for ln in r)), [])
    text, own = "\n".join(lines), [ln for ln in lines if not systemd.match(ln)]
    cause = next((c for c, rx in CAUSES if re.search(rx, text)), "")
    telling = [ln for part in (lines, own) for ln in part if re.search(r"Error|error|Traceback|Failed|failed|exited|malformed|full", ln)]      # what the app said, before what systemd says of it
    return {"cause": cause, "last": (telling or own or lines or [""])[-1][:300]}


# -------------------------------------------------------------------------------------------------------- the trip (see the Hub's travel_*.py)
def trip():
    state, front = load(os.path.join(TRIP, "state.json")), load(os.path.join(TRIP, "front.json"))
    if not isinstance(state, dict):
        return None
    apps = []
    if state.get("hub") == "node" and state.get("phase") == "active":
        for row in (front or {}).get("routes") or []:
            if isinstance(row, dict) and row.get("app"):
                got = ask(f"http://127.0.0.1:8810/api/apps/{row['app']}", 8)
                said = (got.get("json") or {}) if got["code"] == 200 else {}
                apps.append({"id": row["app"], "name": row.get("name") or row["app"], "state": said.get("state") or "", "asleep": bool(said.get("asleep")),
                             "data": [d for d in row.get("data") or [] if isinstance(d, str)]})
    return {"phase": state.get("phase"), "hub": state.get("hub"), "apps": apps}


# -------------------------------------------------------------------------------------------------------- the way out
def reach(host, port=443, timeout=5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def way_out():
    """Router, names, internet and the private network, each measured on its own so that the one that fails is known."""
    _, out, _ = sh(["ip", "-4", "route", "show", "default"], 6)
    m = re.search(r"default via (\S+)", out)
    gateway = m.group(1) if m else ""
    router = bool(gateway) and sh(["ping", "-c", "1", "-W", "2", gateway], 6)[0] == 0
    names = True
    try:
        socket.getaddrinfo("controlplane.tailscale.com", 443)
    except OSError:
        names = False
    internet = any(reach(ip) for ip in ("1.1.1.1", "8.8.8.8", "9.9.9.9"))
    phone = names and reach("fcm.googleapis.com")
    return {"gateway": gateway, "router": router or internet, "names": names, "internet": internet, "phone": phone}


def cert_days(host, port):
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=8) as raw, ctx.wrap_socket(raw, server_hostname=host) as tls:
            return round((ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]) - time.time()) / 86400, 1), ""
    except ssl.SSLCertVerificationError as exc:
        return -1.0 if "expired" in str(exc) else None, str(exc)[:160]
    except (OSError, ValueError, KeyError) as exc:
        return None, f"{type(exc).__name__}: {exc}"[:160]


def when(text):
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)", text or "")
    import calendar
    return calendar.timegm(tuple(int(x) for x in m.groups())) if m and int(m.group(1)) > 1970 else None


def door():
    """The private address: connected or not, when this machine's key and the phones' expire, and each published door opened from here."""
    if not shutil.which("tailscale"):
        return None
    rc, out, err = sh(["tailscale", "status", "--json"], 12)
    try:
        st = json.loads(out)
    except ValueError:
        return {"state": "", "error": (err or out).strip()[:200], "doors": []}
    me = st.get("Self") or {}
    name = str(me.get("DNSName") or "").rstrip(".")
    phones = [{"name": p.get("HostName"), "expires": when(p.get("KeyExpiry")), "seen": time.time() if p.get("Online") else when(p.get("LastSeen")), "online": bool(p.get("Online"))}
              for p in (st.get("Peer") or {}).values() if str(p.get("OS", "")).lower() in ("android", "ios")]
    doors = []
    _, out, _ = sh(["tailscale", "serve", "status", "--json"], 10)
    try:
        web = (json.loads(out or "{}") or {}).get("Web") or {}
    except ValueError:
        web = {}
    for key, conf in web.items():
        host, _, port = key.rpartition(":")
        target = ((conf.get("Handlers") or {}).get("/") or {}).get("Proxy") or ""
        days, error = cert_days(host, int(port))
        doors.append({"host": host, "port": int(port), "to": target, "cert_days": days, "error": error})
    return {"state": st.get("BackendState"), "online": bool(me.get("Online")), "name": name, "expires": when(me.get("KeyExpiry")), "health": (st.get("Health") or [])[:4],
            "phones": phones, "doors": doors}


# -------------------------------------------------------------------------------------------------------- repairs
def mine(name):
    if name not in units():
        raise ValueError(f"{name} is not a service of the family")
    return name + ".service"


def mend():
    what, name = ARGS.get("what"), ARGS.get("unit", "")
    if what in ("restart", "start", "stop"):
        unit = mine(name)
        sh(["systemctl", "--user", "reset-failed", unit], 10)
        rc, _, err = sh(["systemctl", "--user", what, unit], 100)
        return {"ok": rc == 0, "error": err.strip()[-300:]}
    if what == "memory":                                    # cold pages of the family's services go to swap: nothing is stopped
        freed = 0
        for name, row in sorted(units().items(), key=lambda kv: -(kv[1]["memory"] or 0)):
            path = f"/sys/fs/cgroup{row['cgroup']}/memory.reclaim"
            if not row["cgroup"] or not os.path.exists(path) or not row["memory"]:
                continue
            before = row["memory"]
            try:
                with open(path, "w") as fh:
                    fh.write(str(int(before * float(ARGS.get("share", 0.4)))))
            except OSError:
                pass                                        # EAGAIN: it gave back what it could
            after = read(f"/sys/fs/cgroup{row['cgroup']}/memory.current").strip()
            freed += max(0, before - int(after)) if after.isdigit() else 0
        return {"ok": freed > 0, "freed": freed}
    if what == "door":
        rc, _, err = sh(["sudo", "-n", "systemctl", "restart", "tailscaled"], 60)
        return {"ok": rc == 0, "error": err.strip()[-200:]}
    if what == "publish":                                   # a door that was there yesterday and is not today
        rc, _, err = sh(["tailscale", "serve", "--bg", f"--https={int(ARGS['port'])}", str(ARGS["to"])], 40)
        return {"ok": rc == 0, "error": err.strip()[-200:]}
    raise ValueError(f"unknown repair {what!r}")


# -------------------------------------------------------------------------------------------------------- room
def size(path, limit_s=60):
    total, end = 0, time.monotonic() + limit_s
    for root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for n in names:
            try:
                total += os.lstat(os.path.join(root, n)).st_blocks * 512
            except OSError:
                pass
        if time.monotonic() > end:
            break
    return total


def old_files(folder, days, pattern):
    out, edge = [], time.time() - days * 86400
    for root, dirs, names in os.walk(os.path.expanduser(folder)):
        for n in names:
            path = os.path.join(root, n)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if re.search(pattern, n) and st.st_mtime < edge:
                out.append((path, st.st_blocks * 512))
    return out


def clean():
    """Things that come back by themselves when they are needed. Nothing a person made is in this list."""
    do = bool(ARGS.get("do"))
    docker = ["sudo", "-n", "docker"] if sh(["sudo", "-n", "docker", "version"], 10)[0] == 0 else ["docker"]
    rows = []
    rc, out, _ = sh([*docker, "system", "df", "--format", "{{json .}}"], 40)
    df = {}
    for ln in out.splitlines():
        try:
            row = json.loads(ln)
            df[row.get("Type")] = row.get("Reclaimable", "")
        except ValueError:
            pass
    def amount(text):
        m = re.match(r"([\d.]+)\s*([kMGT]?)B", text or "")
        return int(float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[m.group(2)]) if m else 0
    if rc == 0:
        rows.append({"id": "builds", "bytes": amount(df.get("Build Cache"))})
        if do:
            sh([*docker, "builder", "prune", "-f"], 600)
            sh([*docker, "image", "prune", "-f"], 600)      # only images without a name: a recipe's image always has one
    logs = old_files(ARGS.get("remote_dir", "~/sparks"), 14, r"\.log(\.\d+)?$") + old_files(os.path.join(HOME, "faustus-stack"), 14, r"\.log\.\d+$")
    rows.append({"id": "logs", "bytes": sum(b for _, b in logs)})
    if do:
        for path, _ in logs:
            try:
                os.remove(path)
            except OSError:
                pass
        sh(["journalctl", "--user", "--vacuum-size=500M"], 60)
    spare = [os.path.join(HOME, ".cache", x) for x in ("pip", "uv")]
    rows.append({"id": "packages", "bytes": sum(size(p, 20) for p in spare if os.path.isdir(p))})
    if do:
        for p in spare:
            shutil.rmtree(p, ignore_errors=True)
    return {"rows": [r for r in rows if r["bytes"] > 0], "bytes": sum(r["bytes"] for r in rows), "done": do}


def sizes():
    """Folders of the home two levels down, the biggest first: what grew between two nights is the difference."""
    rows, end = {}, time.monotonic() + float(ARGS.get("limit_s", 240))
    for top in sorted(os.listdir(HOME)):
        base = os.path.join(HOME, top)
        if os.path.islink(base) or not os.path.isdir(base):
            continue
        try:
            subs = [e for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for e in subs or []:
            if time.monotonic() > end:
                return {"rows": rows, "complete": False}
            n = size(e.path, 60)
            if n > 200e6:
                rows["~/" + os.path.relpath(e.path, HOME)] = n
    return {"rows": rows, "complete": True}


def look():
    known, deep = ARGS.get("known") or {}, bool(ARGS.get("deep"))
    boot = read("/proc/sys/kernel/random/boot_id").strip()
    out = {"host": socket.gethostname(), "boot": boot, "up_s": float((read("/proc/uptime") or "0").split()[0]), "clock": clock(), "disks": disks(), "heat": hottest(),
           "memory": memory(), "services": services(known, deep), "trip": trip(), "cool": cool()}
    if ARGS.get("boot") and ARGS["boot"] != boot:
        out["last_end"] = last_end(boot)
    if ARGS.get("net"):
        out["net"] = way_out()
        out["door"] = door()
    return out


def main():
    op = ARGS.get("op", "look")
    if op == "pulse":
        write(os.path.join(PLACE, "pulse.json"), {**(ARGS.get("pulse") or {}), "at": time.time()})
        return {"ok": True}
    return {"look": look, "mend": mend, "clean": clean, "sizes": sizes}[op]()


try:
    print(json.dumps(main()))
except Exception as exc:  # noqa: BLE001 - the app reads the reason
    print(json.dumps({"error": f"{type(exc).__name__}: {exc}"[:400], "code": "remote_failed"}))
