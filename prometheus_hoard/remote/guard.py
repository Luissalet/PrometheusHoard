"""Keeps a Spark that is a workshop from overheating, on the Spark itself so it works with everything else off: ``guard.py CONFIG.json``.

Every two seconds it reads the GPU and the board. The person's processes get a number of cores, fewer while the GPU works (GPU or cores at
full, never both), and before the heat that shuts these machines down it stops: the GPU jobs of the workshop are paused (SIGSTOP, nothing
is lost) and only two cores are left until it is cool again. The containers of its jobs run outside the person's cores, so in that stop they
get those two by their own limit. Ending it puts the cores back as they were. State in ``STATE`` for whoever looks."""
import glob
import json
import os
import re
import signal
import subprocess
import sys
import time

C = json.load(open(sys.argv[1], encoding="utf-8"))
ROOT, STATE, UID = os.path.realpath(C["root"]), C["state"], int(C["uid"])
CORES, WITH_GPU, CUT, BOARD_CUT = int(C["cores"]), int(C["cores_gpu"]), float(C["cut_c"]), float(C["board_cut_c"])
SLICE, TWO = f"user-{UID}.slice", 2
going = True


def sh(*cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def gpu():
    """(temperature, percent, megahertz); unknown is taken as hot, never as cold."""
    rc, text = sh("nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu,clocks.sm", "--format=csv,noheader,nounits")
    parts = [re.sub(r"[^\d.]", "", p) for p in text.splitlines()[0].split(",")] if rc == 0 and text else []
    return (float(parts[0] or 99), float(parts[1] or 0), float(parts[2] or 0)) if len(parts) == 3 else (None, 0.0, 0.0)


def board():
    hot = []
    for path in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            hot.append(int(open(path).read()) / 1000)
        except (OSError, ValueError):
            pass
    return max(hot, default=0.0)


def on_gpu():
    """The processes on the GPU that live in the workshop."""
    _, text = sh("nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader")
    out = []
    for pid in {int(p) for p in text.split() if p.isdigit()}:
        try:
            if os.stat(f"/proc/{pid}").st_uid != UID:
                continue
            spots = [os.readlink(f"/proc/{pid}/cwd"), os.readlink(f"/proc/{pid}/exe"), *open(f"/proc/{pid}/cmdline").read().split("\0")]
        except OSError:
            continue
        if any(s.startswith(ROOT + "/") for s in spots):
            out.append(pid)
    return out


def quota(cores):
    """A number of cores for the person's processes; None takes the limit away."""
    return sh("systemctl", "set-property", "--runtime", SLICE, "CPUQuota=" + (f"{round(cores * 100)}%" if cores else ""))[0] == 0


def containers():
    """The containers of the workshop's jobs, by the folder they have mounted."""
    out = []
    for scope in glob.glob(os.path.join(C.get("scopes") or "/sys/fs/cgroup/system.slice", "docker-*.scope")):
        try:
            pid = open(scope + "/cgroup.procs").read().split()[0]
            mounts = open(f"{C.get('proc') or '/proc'}/{pid}/mountinfo").read().splitlines()
        except (OSError, IndexError):
            continue
        if any(ln.split()[3].startswith(ROOT + "/jobs/") for ln in mounts if len(ln.split()) > 4):
            out.append(os.path.basename(scope))
    return out


def slow(scope, among):
    """Leave a container its part of the two cores; the limit it had, to give it back. Nothing when it had less."""
    m = re.fullmatch(r"(?:(\d+)min)?\s*(?:([\d.]+)s)?\s*(?:([\d.]+)ms)?", sh("systemctl", "show", scope, "-p", "CPUQuotaPerSecUSec", "--value")[1])
    had, part = (int(m[1] or 0) * 60 + float(m[2] or 0) + float(m[3] or 0) / 1000 or None) if m else None, TWO / max(1, among)
    if not had or had > part:
        limit(scope, part)
    return had


def limit(scope, cores):
    return sh("systemctl", "set-property", "--runtime", scope, "CPUQuota=" + (f"{round(cores * 100)}%" if cores else ""))[0] == 0


def send(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def stop(*_):
    global going
    going = False


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
given, paused, busy, calm, cuts, last_cut, level = None, [], 0, 0, 0, None, "ok"
slowed = {}                                              # container -> the cores it had


def free_containers():
    for scope, had in slowed.items():
        limit(scope, had)
    slowed.clear()


while going:
    t, use, mhz = gpu()
    b = board()
    hot = t is None or t >= CUT or b >= BOARD_CUT
    cool = t is not None and t <= CUT - 8 and b <= BOARD_CUT - 9
    warm = t is not None and (t >= CUT - 3 or b >= BOARD_CUT - 5)
    busy = min(busy + 1, 5) if use >= 25 else max(busy - 1, 0)
    if hot and level != "cut":
        level, last_cut, cuts = "cut", time.time(), cuts + 1
    elif level == "cut" and cool:
        level = "ok"
        send(paused, signal.SIGCONT)
        paused = []
        free_containers()
    if level != "cut":
        level = "warm" if warm else "ok"
    else:
        fresh = [p for p in on_gpu() if p not in paused]      # also one that begins in the middle of a cut
        send(fresh, signal.SIGSTOP)
        paused += fresh
        boxes = containers()
        for scope in boxes:
            if scope not in slowed:
                slowed[scope] = slow(scope, len(boxes))
    want = TWO if level == "cut" else WITH_GPU if level == "warm" or busy >= 2 else CORES
    calm = calm + 1 if given is not None and want > given else 0
    if want != given and (given is None or want < given or calm >= 5) and quota(want):       # fewer at once, more only when it has held
        given, calm = want, 0
    data = {"pid": os.getpid(), "at": time.time(), "level": level, "gpu_c": t, "board_c": round(b, 1), "gpu": use, "mhz": mhz, "cores": given, "of": os.cpu_count(),
            "gpu_busy": busy >= 2, "paused": paused, "containers": len(slowed), "code": C.get("code") or "", "cuts": cuts, "last_cut": last_cut, "cut_c": CUT, "board_cut_c": BOARD_CUT}
    try:
        with open(STATE + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.chmod(STATE + ".tmp", 0o644)
        os.replace(STATE + ".tmp", STATE)
    except OSError:
        pass
    for _ in range(8):
        if going:
            time.sleep(0.25)
send(paused, signal.SIGCONT)
free_containers()
quota(C.get("had"))                                      # the cores they had before
try:
    os.unlink(STATE)
except OSError:
    pass
