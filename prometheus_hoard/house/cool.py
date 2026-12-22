"""The brake of one Spark, inside it: it slows down before the heat turns the machine off.

A Spark that asks for too much power, or gets too hot, switches off at once, writes nothing and does not wake over the network. So this does not
warn, it acts, and it does it here: with the machine loaded an order over SSH comes late, or never. Every two seconds it reads the sensors of the board and looks where
they will be in fifteen; as they get near the limit it lowers the clocks of the GPU and of the processor, one step or several at a time, and in the last step it
pauses the heavy work of the workshop folder (it goes on where it was when it cools), unless the guard of the workshop is there, which does that itself.
It never touches the model nor the family's services. Cool again, it climbs back slowly, never above the ceiling of that Spark, which it also puts
back after a restart, when the driver has forgotten it. That ceiling is the one a service of that Spark sets at boot, else the one in ``cool.json``;
it is never taken away: without one, the peaks of power of the GPU are what switches these machines off.

Cron starts it every minute and it stays (one at a time). ``cool.json`` beside it: ``{ceiling_mhz, work, ease_c, hard_c, stop_c, free_c}``. What it is
doing is in ``cool-state.json``. ``--once`` prints a reading; ``--off`` leaves everything as it was and takes it out of cron. Clocks need ``sudo -n``; without it
only the pause is left, and the state says so."""

from __future__ import annotations

import fcntl
import glob
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
CRON = "# prometheus-cool"
# GPU ceiling in MHz and share of the processor's top speed, step by step; the last one also pauses the workshop's work.
STEPS = ((None, 1.0), (2000, 0.85), (1700, 0.70), (1300, 0.55), (900, 0.40), (900, 0.40))
PAUSE = len(STEPS) - 1
DEFAULTS = {"ceiling_mhz": None, "work": "~/work", "guard": "~/sparks/workshop/guard.json",
            "ease_c": 92.0, "hard_c": 95.0, "stop_c": 98.0, "free_c": 86.0, "gpu_ease_c": 84.0, "gpu_hard_c": 87.0, "gpu_stop_c": 90.0, "gpu_free_c": 78.0}
EVERY_S, AHEAD_S, CALM_S = 2.0, 15.0, 45.0


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def load(path):
    try:
        return json.loads(read(path) or "{}")
    except ValueError:
        return {}


def own_cap():
    """The clock ceiling somebody already gave this Spark with a service of its own (``nvidia-smi -lgc 0,2200`` at boot): it is respected, not lifted."""
    for path in sorted(glob.glob("/etc/systemd/system/*.service")):
        found = re.search(r"nvidia-smi\b[^\n]*?(?:-lgc|--lock-gpu-clocks)[ =]*\d+,\s*(\d+)", read(path))
        if found:
            return int(found.group(1))
    return None


class Machine:
    """What this Spark lets be read and moved. The tests put an invented one in its place."""

    def __init__(self, work):
        self.work = os.path.realpath(os.path.expanduser(work))
        self.policies = [(p, int(read(p + "/cpuinfo_max_freq") or 0)) for p in sorted(glob.glob("/sys/devices/system/cpu/cpufreq/policy*"))]
        self.zones = [z + "/temp" for z in glob.glob("/sys/class/thermal/thermal_zone*")]

    def sudo(self, cmd, stdin=None):
        try:
            return subprocess.run(["sudo", "-n", *cmd], input=stdin, capture_output=True, text=True, timeout=20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def board(self):
        temps = [int(t) / 1000 for t in (read(z) for z in self.zones) if t.lstrip("-").isdigit()]
        return max((t for t in temps if 0 < t < 150), default=None)

    def gpu(self):
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,clocks.gr", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10).stdout
            temp, clock = (float(x) for x in out.strip().splitlines()[0].split(","))
            return temp, clock
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return None, None

    def set_gpu(self, mhz):
        """None: there was no ceiling before, so what this program lowered is given back."""
        return self.sudo(["nvidia-smi", "-lgc", f"0,{int(mhz)}"] if mhz else ["nvidia-smi", "-rgc"])

    def guarded(self, path):
        """The guard of the workshop is at work here: pausing jobs is its business."""
        try:
            return time.time() - float(load(os.path.expanduser(path)).get("at") or 0) < 15
        except (TypeError, ValueError):
            return False

    def set_cpu(self, share):
        tops = {top for _, top in self.policies if top}
        return bool(tops) and all([self.sudo(["tee", *[p + "/scaling_max_freq" for p, t in self.policies if t == top]], stdin=str(int(top * share))) for top in tops])

    def heavy(self, seconds=1.0):
        """(pid, start) of the workshop's processes that work hard: in the folder by their place, their program or a path of their command."""
        def ticks():
            out = {}
            for pid in (int(p) for p in os.listdir("/proc") if p.isdigit()):
                try:
                    if os.stat(f"/proc/{pid}").st_uid != os.getuid() or pid == os.getpid():
                        continue
                    f = read(f"/proc/{pid}/stat").rsplit(")", 1)[-1].split()
                    out[pid] = (int(f[11]) + int(f[12]), int(f[19]))
                except (OSError, IndexError, ValueError):
                    continue
            return out
        a = ticks()
        time.sleep(seconds)
        b, hz, out = ticks(), os.sysconf("SC_CLK_TCK"), []
        for pid, (used, start) in b.items():
            if pid not in a or a[pid][1] != start or (used - a[pid][0]) / hz / seconds < 0.3:
                continue
            places = [os.path.realpath(f"/proc/{pid}/{x}") for x in ("cwd", "exe")] + read(f"/proc/{pid}/cmdline").split("\0")
            if any(p.startswith(self.work + "/") for p in places):
                out.append((pid, start))
        return out

    def signal(self, pid, start, what):
        try:
            if int(read(f"/proc/{pid}/stat").rsplit(")", 1)[-1].split()[19]) == start:
                os.kill(pid, what)
                return True
        except (OSError, IndexError, ValueError):
            pass
        return False


class Brake:
    def __init__(self, conf, state, machine, *, now=time.time):
        self.conf, self.state, self.m, self.now = {**DEFAULTS, **{k: v for k, v in conf.items() if v is not None}}, state, machine, now
        self.temps = deque(maxlen=12)
        self.level, self.changed, self.cool_since, self.gpu_read, self.gpu_temp, self.top = 0, 0.0, None, 0.0, None, 0.0
        self.clocks, self.calm = True, CALM_S

    # ---------------------------------------------------------------- moving
    def begin(self):
        """After a start of the machine or of this program: the ceiling in place, and nothing left paused by a brake that died."""
        self.release()
        self.apply(0)
        self.log("start")

    def ceiling(self, mhz):
        top = self.conf["ceiling_mhz"]
        return top if mhz is None else min(mhz, top) if top else mhz

    def apply(self, level):
        mhz, share = STEPS[level]
        top = self.ceiling(mhz)
        gpu, cpu = self.m.set_gpu(top) if top or self.state.get("gpu_mhz") else True, self.m.set_cpu(share)
        self.clocks = gpu or cpu
        self.level, self.changed = level, self.now()
        self.state.update(level=level, gpu_mhz=top, cpu_share=share, clocks=self.clocks, gpu_ok=gpu, cpu_ok=cpu)

    def pause(self):
        if self.m.guarded(self.conf["guard"]):
            return
        paused = self.state.setdefault("paused", [])
        for pid, start in self.m.heavy():
            if [pid, start] not in paused and self.m.signal(pid, start, signal.SIGSTOP):
                paused.append([pid, start])

    def release(self):
        for pid, start in self.state.pop("paused", None) or []:
            self.m.signal(pid, start, signal.SIGCONT)

    def log(self, what, **more):
        rows = self.state.setdefault("log", [])
        rows.append({"at": round(self.now(), 1), "what": what, "level": self.level, **more})
        del rows[:-120]

    # ---------------------------------------------------------------- one look
    def tick(self):
        now, c = self.now(), self.conf
        board = self.m.board()
        if (board or 0) >= 70 or self.level or now - self.gpu_read >= 20:
            self.gpu_read, self.gpu_temp = now, self.m.gpu()[0]
        if board is None and self.gpu_temp is None:
            self.state.update(at=now, board_c=None, gpu_c=None)
            return self.level
        self.temps.append((now, board if board is not None else self.gpu_temp))
        t0, first = self.temps[0]
        last = self.temps[-1][1]
        slope = (last - first) / (now - t0) if now - t0 >= 4 else 0.0
        soon = last + max(0.0, min(slope, 0.6)) * AHEAD_S       # a jump of one reading is not a trend
        gpu = self.gpu_temp or 0.0
        self.top = max(self.top, last)
        rank = 3 if last >= c["stop_c"] or gpu >= c["gpu_stop_c"] else 2 if soon >= c["hard_c"] or gpu >= c["gpu_hard_c"] else 1 if soon >= c["ease_c"] or gpu >= c["gpu_ease_c"] else 0
        want = self.level
        if rank == 3:
            want = PAUSE
        elif rank == 2 and now - self.changed >= 4:
            want = min(PAUSE, max(3, self.level + 1))
        elif rank == 1 and now - self.changed >= 8 and (slope > -0.05 or self.level == 0):      # already going down: that step is enough
            want = min(PAUSE - 1, self.level + 1) if self.level < PAUSE else self.level
        calm = last <= c["free_c"] and gpu <= c["gpu_free_c"]
        self.cool_since = (self.cool_since or now) if calm else None
        if calm and self.level and now - max(self.cool_since, self.changed) >= self.calm:
            want = self.level - 1
        if want != self.level:
            before = self.level
            if want > before and self.state.get("climbed", 0) > now - 180:      # it climbed too soon: next time it waits longer
                self.calm = min(600.0, self.calm * 2)
            elif want < before:
                self.state["climbed"] = now
            if before == PAUSE and want < PAUSE:
                self.release()
            self.apply(want)
            self.log("down" if want > before else "up", board_c=round(last, 1), gpu_c=gpu or None)
            if want > before and not before:
                self.state["since"] = now
            if not want:
                self.state["last"] = {"from": self.state.pop("since", now), "to": now, "peak_c": round(self.top, 1)}
                self.top = 0.0
        if not self.level and now - self.changed > 1800:
            self.calm = CALM_S
        if self.level == PAUSE and rank:
            self.pause()                                          # also what has started since
        self.state.update(at=now, board_c=round(last, 1), gpu_c=self.gpu_temp, rank=rank, peak_c=round(self.top, 1), slope=round(slope, 2))
        return self.level

    def off(self):
        self.release()
        self.apply(0)
        self.log("off")


def crontab(line):
    old = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout.splitlines()
    new = [ln for ln in old if CRON not in ln] + ([line] if line else [])
    if new != old:
        subprocess.run(["crontab", "-"], input="\n".join(new) + "\n" if new else "", text=True, check=True)
    return new != old


def save(path, value):
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(value, fh)
    os.replace(path + ".tmp", path)


def main():
    conf_path, state_path = os.path.join(HERE, "cool.json"), os.path.join(HERE, "cool-state.json")
    conf = load(conf_path)
    conf["ceiling_mhz"] = own_cap() or conf.get("ceiling_mhz")
    machine = Machine(conf.get("work") or DEFAULTS["work"])
    if "--once" in sys.argv:
        print(json.dumps({"board_c": machine.board(), "gpu": machine.gpu(), "policies": len(machine.policies), "heavy": len(machine.heavy())}))
        return
    if "--install" in sys.argv:
        print(json.dumps({"ok": True, "changed": crontab(f"* * * * * /usr/bin/python3 {HERE}/cool.py >/dev/null 2>&1 {CRON}")}))
        return
    lock = open(os.path.join(HERE, "cool.lock"), "a+")
    if "--off" in sys.argv:
        crontab("")
        open(os.path.join(HERE, "cool.off"), "w").close()
        fcntl.flock(lock, fcntl.LOCK_EX)                          # the running one sees the file, lets go and leaves
        os.remove(os.path.join(HERE, "cool.off"))
        print(json.dumps({"ok": True}))
        return
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    state = {k: v for k, v in load(state_path).items() if k in ("log", "paused", "last", "gpu_mhz")}
    state.update(pid=os.getpid(), boot=read("/proc/sys/kernel/random/boot_id"))
    brake = Brake(conf, state, machine)
    stop = []
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.append(1))
    brake.begin()
    seen, mine = os.stat(conf_path).st_mtime if os.path.exists(conf_path) else 0, os.stat(os.path.abspath(__file__)).st_mtime
    saved = 0.0
    try:
        while not stop and not os.path.exists(os.path.join(HERE, "cool.off")):
            level = brake.tick()
            if time.time() - saved >= (2 if level else 10):
                save(state_path, state)
                saved = time.time()
            now_conf = os.stat(conf_path).st_mtime if os.path.exists(conf_path) else 0
            if (now_conf, os.stat(os.path.abspath(__file__)).st_mtime) != (seen, mine) and not level:
                break                                             # new settings or a new version: cron starts it again within the minute
            time.sleep(EVERY_S)
    finally:
        brake.off()
        save(state_path, state)


if __name__ == "__main__":
    main()
