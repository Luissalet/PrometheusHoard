# prometheus:relay
"""Everything the post moves: the live copy to the Sparks that can carry on, the programs the apps need there, the copy put in place, the work brought back,
and the address the phone knows. ``post.py`` decides; this does it. Standard library only."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import html
import http.client
import io
import json
import os
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flow  # noqa: E402
import keep  # noqa: E402
import merge  # noqa: E402
import trip  # noqa: E402
from ground import HERE, clock, free, full, healthy, load, save, sound  # noqa: E402

KIT_S = 6 * 3600.0
WAITING = "/static/relevo"                       # where the page of ``page()`` is: a path the phone's copy of Faustus does not answer by itself
PLACE = "~/.local/share/prometheus-house/relay"


def tagged(t):
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(t))


def roots_of(apps, base=None):
    """Where the data of every app is, as ``flow.Source`` wants it: the one in use, or a copy under ``base``."""
    return {a["id"]: {"path": os.path.join(base, a["id"]) if base else os.path.join(full(a["root"]), a["data"]), "skip": a.get("skip") or [], "vital": a.get("vital") or []} for a in apps}


def copy_tree(src, dst):
    subprocess.run(["cp", "-a", "--reflink=auto", src + "/.", dst], check=True, stdin=subprocess.DEVNULL, capture_output=True)


def end(proc, grace=5.0):
    if proc is None or proc.poll() is not None:
        return
    with contextlib.suppress(OSError):
        proc.terminate()
    try:
        proc.wait(grace)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        proc.wait()


class Mover:
    def __init__(self, post):
        self.post, self.conf, self.core = post, post.conf, post.conf["apps"]
        self.threads: dict[str, threading.Thread] = {}
        self.procs: dict[str, list] = {}
        self.kits: dict[str, tuple[float, str]] = {}
        self.ways: dict[str, int] = {}
        self.go = threading.Event()
        self.lent, self.lent_to, self.web, self.tail, self.held = None, "", None, None, -1e9

    @property
    def apps(self):
        """Faustus and Hermes, and the Hub with its apps while they are on a trip here."""
        return getattr(self.post, "apps", self.core)

    # ------------------------------------------------------------------ the other machines
    def ssh(self, name, command):
        node = self.post.nodes[name]
        target = f"{node['user']}@{node['hosts'][self.ways.get(name, 0) % len(node['hosts'])]}" if node.get("user") else node["ssh"]
        return [*[full(x) if x.startswith("~") else x for x in self.conf["ssh"]], target, command]

    def other_way(self, name):
        """The next time, by another of its addresses."""
        self.ways[name] = self.ways.get(name, 0) + 1

    def place(self, name):
        return self.post.nodes[name].get("place") or PLACE

    def over_ssh(self, name, what, n=None, timeout=120):
        """What the post of another Spark answers when asked from inside it; None when it cannot be known."""
        for _ in self.post.nodes[name]["hosts"]:
            try:
                r = subprocess.run(self.ssh(name, f"python3 {self.place(name)}/post.py {what}" + (f" {n}" if n is not None else "")), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
                return json.loads(r.stdout.strip().splitlines()[-1])
            except IndexError:
                if r.returncode != 255 or not any(x in r.stderr for x in ("Connection timed out", "Connection refused", "No route to host", "Network is unreachable")):
                    return None
                self.other_way(name)                         # it did not even get there: nothing was asked yet
            except (OSError, subprocess.SubprocessError, ValueError):
                return None
        return None

    # ------------------------------------------------------------------ home -> the others
    def keep_flows(self):
        self.go.set()
        plan = {"roots": roots_of(self.apps), "tick_s": self.conf.get("tick_s") or flow.TICK_S}
        if load("flow.json") != plan:              # also when a trip begins or ends
            save("flow.json", plan)
            for pair in list(self.procs.values()):
                for p in pair:
                    end(p)
        for name, node in self.post.nodes.items():
            if node["role"] != "stand":
                continue
            for what, run in (("flow", self._flow), ("kit", self._kit)):
                t = self.threads.get(f"{what}-{name}")
                if t is None or not t.is_alive():
                    t = self.threads[f"{what}-{name}"] = threading.Thread(target=run, args=(name,), daemon=True, name=f"relay-{what}-{name}")
                    t.start()

    def stop_flows(self):
        self.go.clear()
        for pair in list(self.procs.values()):
            for p in pair:
                end(p)
        with contextlib.suppress(OSError):
            os.remove(os.path.join(HERE, "flow.json"))

    def mine(self):
        return self.go.is_set() and self.post.term["holder"] == self.post.me

    def _flow(self, name):
        row, wait = self.post.flows.setdefault(name, {}), 5.0
        while self.mine():
            t0 = time.monotonic()
            try:
                self._pipe(name, row)
            except OSError as exc:
                row["error"] = str(exc)[:200]
            if time.monotonic() - t0 > 60:
                wait = 5.0
            else:
                wait = min(300.0, wait * 2)
                self.other_way(name)
            for _ in range(int(wait * 2)):
                if not self.mine():
                    return
                time.sleep(0.5)

    def _pipe(self, name, row, *extra):
        """``flow.py send`` here and ``flow.py keep`` there, each one's output into the other."""
        place, errors = self.place(name), open(os.path.join(HERE, f"flow-{name}.log"), "wb")
        there = subprocess.Popen(self.ssh(name, f"python3 {place}/flow.py keep {place} {self.post.me} {self.post.term['n']}"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
        here = subprocess.Popen([sys.executable, os.path.join(HERE, "flow.py"), "send", os.path.join(HERE, "flow.json"), *extra], stdin=there.stdout, stdout=there.stdin, stderr=subprocess.PIPE, text=True)
        there.stdin.close()
        there.stdout.close()
        errors.close()
        self.procs[name] = [here, there]
        ok = full_copy = False
        try:
            for line in here.stderr:
                with contextlib.suppress(ValueError):
                    said = json.loads(line)
                    if "seq" in said:
                        ok = True
                        full_copy = full_copy or said["has"] > 0
                        row.update(at=said["at"], sent=said["sent"], late=said["late"], seconds=said["seconds"], error="")
                        armed = load("armed.json", {}) or {}
                        if name not in armed and full_copy:
                            save("armed.json", {**armed, name: said["at"]})
                    elif said.get("cut"):
                        row["error"] = said["cut"]
        finally:
            end(here)
            end(there)
            self.procs.pop(name, None)
        if not ok:
            with open(os.path.join(HERE, f"flow-{name}.log"), encoding="utf-8", errors="replace") as fh:
                row["error"] = fh.read()[-200:].strip() or row.get("error") or "it does not connect"
        return ok

    def _revision(self):
        out = []
        for a in self.apps:
            with contextlib.suppress(OSError):
                out.append(str(os.stat(os.path.join(trip.folder(a), "front.json") if a["id"] == trip.ID else os.path.join(full(a["root"]), ".placement-revision")).st_mtime_ns))
        return " ".join(out)

    def _kit(self, name):
        """The programs: code, packages, browser. Now and then, and as soon as home gets a new version."""
        while self.mine():
            last, rev = self.kits.get(name, (-1e9, ""))
            now = self._revision()
            if time.monotonic() - last > KIT_S or now != rev:
                try:
                    self.send_kit(name)
                    self.kits[name] = (time.monotonic(), now)
                    self.post.flows.setdefault(name, {}).update(kit=self.post.wall(), kit_error="")
                except (OSError, subprocess.SubprocessError) as exc:
                    self.post.flows.setdefault(name, {})["kit_error"] = str(exc)[-300:]
                    self.post.log(f"the programs did not reach {name}: {str(exc)[-300:]}")
                    self.kits[name] = (time.monotonic() - KIT_S + 600, now)
            for _ in range(60):
                if not self.mine():
                    return
                time.sleep(1)
                if self._revision() != now:
                    break

    def send_kit(self, name):
        def rsync(src, dst, *more):
            r = subprocess.run(["nice", "-n", "15", "rsync", "-a", "--delete", "--mkpath", *more, "-e", shlex.join(self.ssh(name, "x")[:-2]), src, f"{self.ssh(name, 'x')[-2]}:{dst}"],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3600)
            if r.returncode not in (0, 24):              # 24: some file went away meanwhile, as in any program that is running
                raise OSError(r.stderr[-300:])

        def there(path):
            return path.removeprefix("~/")
        for a in self.apps:
            if a["id"] == trip.ID:
                rsync(trip.folder(a) + "/", "./" * (a["root"] == "~") + os.path.join("" if a["root"] == "~" else there(a["root"]), a["data"]) + "/", *(f"--exclude=/{s[1:]}" for s in a["skip"] if s[0] == "!"),
                      *(f"--exclude={s}" for s in trip.OURS), "--exclude=/*.lock", "--exclude=__pycache__")
                continue
            rsync(full(a["root"]) + "/", there(a["root"]) + "/", f"--exclude=/{a['data']}", f"--exclude=/{a['data']}.antes-*", f"--exclude=/{a['data']}.new-relay", "--exclude=__pycache__")
            for k in a.get("kit") or []:
                if os.path.isdir(os.path.join(full(a["root"]), a["data"], k)):
                    rsync(os.path.join(full(a["root"]), a["data"], k) + "/", f"{there(a['root'])}/{a['data']}/{k}/")
        for e in self.conf.get("extras") or []:
            if os.path.isdir(full(e)):
                rsync(full(e) + "/", there(e) + "/")

    # ------------------------------------------------------------------ the copy becomes the data
    def put_copy_in_place(self):
        """A copy of the copy: the one of the moment home went off stays as it was, to know later what each side wrote."""
        keeper = flow.Keeper(HERE)
        with keeper.alone():
            keeper.settle()
        notes, tag, moves, apps = [], tagged(self.post.wall()), [], trip.apps(self.conf, "ready")
        with contextlib.suppress(OSError):
            os.remove(os.path.join(HERE, "trip.json"))
        need = sum(os.path.getsize(os.path.join(d, f)) for a in apps for d, _s, fs in os.walk(os.path.join(HERE, "live", a["id"])) for f in fs if not os.path.islink(os.path.join(d, f)))
        if shutil.disk_usage(HERE).free < need + 5 * 10**9:
            raise OSError("there is no room to carry on here")
        for a in apps:
            data = os.path.join(full(a["root"]), a["data"])
            new = data + ".new-relay"
            shutil.rmtree(new, ignore_errors=True)
            os.makedirs(new, mode=0o700)
            copy_tree(os.path.join(HERE, "live", a["id"]), new)
            moves.append((a, data, new))
        dbs = [(a, new, os.path.relpath(os.path.join(d, f), new)) for a, _data, new in moves for d, _s, fs in os.walk(new) for f in fs if not f.endswith(flow.JOURNALS) and flow.is_db(os.path.join(d, f))]
        with ThreadPoolExecutor(4) as pool:
            said = list(pool.map(lambda x: sound(os.path.join(x[1], x[2])), dbs))
        for (a, new, rel), bad in zip(dbs, said):
            if not bad:
                continue
            if rel in (a.get("vital") or []):
                raise RuntimeError(f"{a['id']}/{rel} is damaged in the copy: {bad}")
            os.replace(os.path.join(new, rel), os.path.join(new, rel + ".damaged"))
            notes.append(f"{a['id']}/{rel}: {bad}")
        for a, data, new in moves:
            if a["id"] == trip.ID and os.path.isdir(data):
                self.carry_over(a, data, new, [])
            for k in a.get("kit") or []:
                if os.path.isdir(os.path.join(data, k)) and not os.path.exists(os.path.join(new, k)):
                    os.makedirs(os.path.dirname(os.path.join(new, k)), exist_ok=True)
                    os.rename(os.path.join(data, k), os.path.join(new, k))
            if os.path.isdir(data):
                os.rename(data, f"{data}.antes-{tag}")
            os.rename(new, data)
            self.prune(data)
            if a["id"] == trip.ID:
                said = self.keep_door() if self.conf.get("address") is not None else {}
                name, was = str(said.get("url") or "").split("//")[-1].split(":")[0], (self.conf.get("url") or "").split("//")[-1].split(":")[0].split("/")[0]
                bins = full((self.conf.get("address") or {}).get("bin") or PLACE + "/../tailscale")
                trip.ready_to_adopt(a, self.post.term.get("from") or self.post.home, address=(os.path.join(bins, "tailscale"), os.path.join(HERE, "address", "sock")) if name else None, was=was, now=name)
                save("trip.json", {"at": self.post.wall(), "name": name})
        return notes

    @staticmethod
    def prune(data, keep=2):
        base = os.path.dirname(data)
        for old in sorted(n for n in os.listdir(base) if n.startswith(os.path.basename(data) + ".antes-"))[:-keep]:
            shutil.rmtree(os.path.join(base, old), ignore_errors=True)

    def data_becomes_copy(self):
        """Home has everything, checked: what was written here is from now on the copy, so nothing has to travel again."""
        for a in self.apps:
            data, live = os.path.join(full(a["root"]), a["data"]), os.path.join(HERE, "live", a["id"])
            if not os.path.isdir(data):
                continue
            shutil.rmtree(live, ignore_errors=True)
            programs = data + ".new-relay"
            if a["id"] == trip.ID:                 # the programs stay where they are, and nothing of ours among them
                shutil.rmtree(programs, ignore_errors=True)
                os.makedirs(programs, mode=0o700)
                self.carry_over(a, data, programs, [])
                shutil.rmtree(os.path.join(programs, "hands"), ignore_errors=True)
            os.rename(data, live)
            if a["id"] == trip.ID:
                os.rename(programs, data)
            for k in a.get("kit") or []:
                if os.path.isdir(os.path.join(live, k)):
                    os.makedirs(os.path.dirname(os.path.join(data, k)), exist_ok=True)
                    os.rename(os.path.join(live, k), os.path.join(data, k))
            for d, dirs, files in os.walk(live):
                for n in [*dirs, *files]:
                    p = os.path.join(d, n)
                    if flow.left_out(os.path.relpath(p, live), a.get("skip") or []):
                        if n in dirs:
                            dirs.remove(n)
                            shutil.rmtree(p, ignore_errors=True)
                        else:
                            os.remove(p)
        with contextlib.suppress(OSError):
            os.remove(os.path.join(HERE, "trip.json"))
        save("live.json", {"from": self.post.me, "seq": 0, "at": self.post.wall(), "late": {}, "kept": self.post.wall()})

    # ------------------------------------------------------------------ and back home
    def fetch(self, name, what, folder):
        """The data of the one in charge (``data``), or the copy it started from (``live``), into a folder of this machine."""
        os.makedirs(folder, mode=0o700, exist_ok=True)
        t0 = self.post.wall()
        p = subprocess.Popen(self.ssh(name, f"python3 {self.place(name)}/post.py send {what}"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        errors: list[bytes] = []
        threading.Thread(target=lambda: errors.append(p.stderr.read()), daemon=True).start()
        keeper = flow.Keeper(folder, sender=name)
        try:
            with contextlib.suppress(flow.Cut):
                keeper.serve(p.stdout, p.stdin)
        finally:
            with contextlib.suppress(OSError):
                p.stdin.close()
            end(p, 10)
        if (keeper.said().get("kept") or 0) < t0:
            raise OSError(f"{name} did not send everything: {b''.join(errors)[-200:].decode(errors='replace')}")
        return keeper.said()

    def bring_back(self, name):
        post, t = self.post, self.post.term
        n, back, base = t["n"], os.path.join(HERE, "back"), os.path.join(HERE, "base")
        post.phase = "back"
        post.log(f"bringing the work back from {name}")
        shutil.rmtree(back, ignore_errors=True)
        self.fetch(name, "data", back)                       # it keeps working meanwhile
        old = {}
        if t.get("why") == "off":
            self.fetch(name, "live", base)
            old = merge.differences(flow.sums(roots_of(self.apps)), flow.sums(roots_of(self.apps, os.path.join(base, "live"))))
        said = self.over_ssh(name, "rest", n, timeout=180)
        if not said or not said.get("ok"):
            raise RuntimeError(f"{name} does not stop: {(said or {}).get('error') or 'no answer'}")
        moved = []
        try:
            self.fetch(name, "data", back)                   # only what it wrote while the rest was travelling
            theirs = self.over_ssh(name, "sums", timeout=600)
            here = [a for a in [*self.core, *([self.conf["trip"]] if self.conf.get("trip") else [])] if a["id"] != trip.ID or os.path.isdir(os.path.join(back, "live", trip.ID))]
            mine = flow.sums(roots_of(here, os.path.join(back, "live")))
            if not theirs or theirs.get("sums") != mine:
                raise RuntimeError("what came back is not what is there")
            old = [p for p in old if p.partition("/")[0] in {a["id"] for a in here} and p != f"{trip.ID}/state.json"]
            kept = merge.last_minutes(roots_of(here), os.path.join(base, "live"), os.path.join(back, "live"), old) if old else {}
            moved = self.swap(os.path.join(back, "live"), tagged(post.wall()), here)
            said = self.over_ssh(name, "cede", n + 1, timeout=60)
            for _ in range(12):
                if said is not None or post.term["n"] > n:
                    break
                time.sleep(5)                                # the answer was lost: what it says of itself counts
                post.look()
            if not (said and said.get("ok")) and not (post.term["n"] == n + 1 and post.term["holder"] == post.me):
                raise RuntimeError(f"{name} does not hand over: {(said or {}).get('error') or 'no answer'}")
        except Exception:
            self.unswap(moved)
            self.over_ssh(name, "resume", n, timeout=30)
            raise
        post.write({"n": n + 1, "holder": post.me, "since": post.wall(), "why": "back", "from": name, "served": True, "kept": kept})
        self.lend_address("")
        post.cleared = True
        save("cleared.json", {"boot": post.boot, "at": post.wall()})
        bad = ""
        for a in self.core:
            bad = bad or (post.hands.start(a) if post.hands.wanted(a) else "")
        with contextlib.suppress(RuntimeError):
            post.wait_healthy()
        if bad or not all(healthy(a) for a in self.core if post.hands.wanted(a)):
            for a in self.apps:
                post.hands.stop(a)
            self.unswap(moved, keep=True)
            said = self.over_ssh(name, "take", n + 2, timeout=60)
            if said and said.get("ok"):
                post.write({"n": n + 2, "holder": name, "since": post.wall(), "why": "moved", "from": post.me, "served": True})
            else:
                post.owe = True
            raise RuntimeError(f"the apps did not answer at home with what came back: {bad}")
        for a in here:
            if a["id"] == trip.ID:
                trip.arrived(a, name)
                post.start_trip(a)
        shutil.rmtree(back, ignore_errors=True)
        shutil.rmtree(base, ignore_errors=True)
        for a in here:
            self.prune(os.path.join(full(a["root"]), a["data"]))
        names, names_en = post.names()
        more = merge.words(kept)
        post.tell(f"back-{n + 1}", (f"{names} han vuelto a la {post.me}", " ".join(x for x in (f"Con todo lo escrito en la {name}.", more[0]) if x)),
                  (f"{names_en} are back in {post.me}", " ".join(x for x in (f"With everything written in {name}.", more[1]) if x)))

    @staticmethod
    def carry_over(a, old, new, carried):
        """What never travels (caches, logs, profiles, programs) goes from one folder to the other; ``carried`` gets what went."""
        only = [s[1:] for s in a.get("skip") or [] if s.startswith("!")]
        for d, dirs, files in os.walk(old):
            for n in [*dirs, *files]:
                rel = os.path.relpath(os.path.join(d, n), old)
                if not flow.left_out(rel, a.get("skip") or []):
                    continue
                if n in dirs:
                    dirs.remove(n)
                to, program = os.path.join(new, rel), bool(only) and not any(flow.matches(rel, s) and rel.count("/") >= s.count("/") for s in only)
                if program:
                    os.makedirs(os.path.dirname(to), exist_ok=True)
                elif n.endswith(("-shm", ".pid", ".lock", ".sock")) or not os.path.isdir(os.path.dirname(to)):
                    continue
                if os.path.lexists(to):
                    continue
                os.rename(os.path.join(d, n), to)
                carried.append(rel)

    def swap(self, new, tag, apps):
        """What came back takes the place of what there was, which stays beside it. What never travels (caches, logs, profiles) goes along."""
        done = []
        try:
            for a in apps:
                data = os.path.join(full(a["root"]), a["data"])
                aside, row = f"{data}.antes-{tag}", {"data": data, "carried": []}
                row["aside"] = aside
                os.rename(data, aside)
                done.append(row)
                os.rename(os.path.join(new, a["id"]), data)
                self.carry_over(a, aside, data, row["carried"])
        except OSError:
            self.unswap(done)
            raise
        return done

    @staticmethod
    def unswap(done, keep=False):
        for row in reversed(done):
            data, aside = row["data"], row["aside"]
            for rel in row["carried"]:
                with contextlib.suppress(OSError):
                    os.rename(os.path.join(data, rel), os.path.join(aside, rel))
            if os.path.isdir(aside):
                if os.path.isdir(data):
                    if keep:
                        os.rename(data, aside.replace(".antes-", ".antes-0fallida-"))
                    else:
                        shutil.rmtree(data, ignore_errors=True)
                os.rename(aside, data)

    def reclaim(self, name):
        """The other one took charge and never wrote anything: it only has to say it lets go."""
        n = self.post.term["n"]
        said = self.over_ssh(name, "cede", n + 1, timeout=60)
        if not said or not said.get("ok"):
            raise RuntimeError(f"{name} does not let go: {(said or {}).get('error') or 'no answer'}")
        self.lend_address("")
        self.post.owe = True
        self.post.write({"n": n + 1, "holder": self.post.me, "since": self.post.wall(), "why": "back", "from": name, "served": True})

    def move(self, name):
        """On purpose, with both up: stop, send the last of it, check both ends and only then hand over."""
        post, n = self.post, self.post.term["n"]
        post.phase = "move"
        post.log(f"moving to {name}")
        self.hold(now=True)                                  # the house would take for a fall what is stopped here on purpose, and start it halfway
        left = [a["id"] for a in self.apps if not post.hands.stop(a)]
        asked = False
        try:
            if left:
                raise RuntimeError(", ".join(left) + " did not stop")
            if any(a["id"] == trip.ID and not post.hands.wanted(a) for a in self.apps):
                raise RuntimeError("the trip is on its way back to the PC")
            self.stop_flows()
            for t in list(self.threads.values()):
                t.join(20)
            self.go.set()
            save("flow.json", {"roots": roots_of(self.apps)})
            if not self._pipe(name, post.flows.setdefault(name, {}), "--once"):
                raise RuntimeError(f"the copy did not arrive: {post.flows[name].get('error')}")
            theirs, mine = self.over_ssh(name, "sums live", timeout=600), flow.sums(roots_of(self.apps))
            if not theirs or theirs.get("sums") != mine:
                raise RuntimeError("the copy there is not what is here")
            asked, said = True, self.over_ssh(name, "take", n + 1, timeout=60)
            if said and said.get("ok"):
                post.write({"n": n + 1, "holder": name, "since": post.wall(), "why": "moved", "from": post.me, "served": False})
                return
            if said is None:                                 # it may have said yes: nothing starts here until somebody can tell
                raise RuntimeError(f"{name} did not answer when it had to take over")
            asked = False
            raise RuntimeError(f"{name}: {said.get('error')}")
        except Exception:
            post.owe = True
            if not asked:                                    # it all stays here: the house looks after it again
                self.hold(0, now=True)
            if asked:
                post.cleared, post.asking = False, post.mono()
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(HERE, "cleared.json"))
            raise
        finally:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(HERE, "flow.json"))

    # ------------------------------------------------------------------ the address the phone knows
    def lend_address(self, name):
        """Home is back but another one is in charge: what arrives at home's address goes on to it, through home's own SSH."""
        if self.lent is not None and (self.lent.poll() is not None or self.lent_to != name):
            end(self.lent)
            self.lent = None
        if name and self.lent is None and all(free(a["port"]) for a in self.core):
            ports = [x for a in self.core for x in ("-L", f"127.0.0.1:{a['port']}:127.0.0.1:{a['port']}")]
            cmd = self.ssh(name, "true")
            self.lent, self.lent_to = subprocess.Popen([*cmd[:-2], "-N", "-o", "ExitOnForwardFailure=yes", *ports, cmd[-2]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), name
        if name:
            self.hold()

    def hold(self, minutes=30, now=False):
        """So nobody at home starts, in good faith, what has to stay stopped. With 0 minutes, the house may look after it again."""
        port = self.conf.get("house_port")
        if not port or not now and time.monotonic() - self.held < 1200:
            return
        self.held = time.monotonic() if minutes else float("-inf")
        with contextlib.suppress(OSError, http.client.HTTPException):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("POST", "/api/ui/call", json.dumps({"name": "house_hold", "arguments": {"minutes": minutes, "why": "relay"}}), {"Content-Type": "application/json"})
            c.getresponse().read()

    def page(self, why):
        """While home cannot tell who has the last word, its address says so and has the button."""
        self.lend_address("")
        self.hold()
        if self.web is not None or not free(self.apps[0]["port"]):
            return
        post, es = self.post, self.conf.get("lang", "es") == "es"

        class Page(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, text, kind="text/html; charset=utf-8"):
                self.send_response(503)            # never 200: the phone keeps what is right as if it were Faustus
                self.send_header("Content-Type", kind)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(text)))
                self.end_headers()
                self.wfile.write(text)

            def refuse(self):
                """An app or a phone that goes on with its own: nothing it sends here may count as somebody pressing the button."""
                with contextlib.suppress(OSError, ValueError):
                    self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1 << 24))
                self.answer(json.dumps({"ok": False, "error": "waiting for another Spark to say who has the last word"}).encode(), "application/json")

            do_PUT = do_PATCH = do_DELETE = refuse

            def do_GET(self):  # noqa: N802
                if "text/html" not in (self.headers.get("Accept") or "") or self.path.startswith("/api/"):
                    return self.refuse()
                h, since = post.term["holder"], clock(post.term["since"])
                if h == post.me:
                    lines = ["No sé si otra Spark siguió con tus datos mientras esta estaba apagada: ninguna contesta.", "Si contestan, sigo yo solo.", f"Seguir en la {post.me}"] if es else [
                        "I cannot tell whether another Spark went on with your data while this one was off: none answers.", "If they do, I go on by myself.", f"Go on in {post.me}"]
                else:
                    lines = [f"La {h} tiene lo escrito desde las {since} y no contesta.", "Si vuelve, lo traigo yo solo. Si sigues aquí, eso se queda en ella y no se borra.", f"Seguir en la {post.me} sin eso"] if es else [
                        f"{h} has what was written since {since} and does not answer.", "If it comes back I bring it by myself. If you go on here, that stays there and is not deleted.", f"Go on in {post.me} without it"]
                self.answer(self.sheet(f"<p><b>{html.escape(lines[0])}</b><p>{html.escape(lines[1])}<form method=post action='{WAITING}/aqui'><button>{html.escape(lines[2])}</button></form>", 15))

            def sheet(self, body, again, to=""):
                return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><meta http-equiv=refresh content='{again}{to}'><title>Faustus</title>"
                        "<style>body{font:17px/1.5 system-ui;max-width:34rem;margin:18vh auto;padding:0 1.2rem;color:#222;background:#faf9f7}button{font:inherit;padding:.6rem 1rem;border:1px solid #888;border-radius:6px;"
                        "background:none;color:inherit}@media(prefers-color-scheme:dark){body{color:#ddd;background:#181716}}</style>"
                        + body).encode()

            def do_POST(self):  # noqa: N802
                if self.path != WAITING + "/aqui":
                    return self.refuse()
                post.order = "here"
                self.answer(self.sheet("<p><b>" + ("Arrancando" if es else "Starting") + "</b>", 30, "; url=/"))
        with contextlib.suppress(OSError):
            self.web = ThreadingHTTPServer(("127.0.0.1", self.apps[0]["port"]), Page)
            self.web.daemon_threads = True
            threading.Thread(target=self.web.serve_forever, daemon=True).start()

    def close_page(self):
        if self.web is not None:
            self.web.shutdown()
            self.web.server_close()
            self.web = None

    # The Spark that goes on has an address of its own in the person's private network, from a program without privileges. It is there from the day it is set up
    # (``post.py address`` gives the link the person opens once), so nothing has to be asked of anybody when it is needed. It also hears from outside the house
    # whether home is still on the network.
    def cli(self, *args, timeout=15):
        a = self.conf.get("address") or {}
        bins, folder = full(a.get("bin") or PLACE + "/../tailscale"), os.path.join(HERE, "address")
        return subprocess.run([os.path.join(bins, "tailscale"), f"--socket={folder}/sock", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)

    def raise_door(self):
        """The program is up, and what it says of itself."""
        a = self.conf.get("address")
        if a is None:
            return {}
        folder = os.path.join(HERE, "address")
        for turn in range(40):
            with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                said = json.loads(self.cli("status", "--json").stdout)
                if said.get("BackendState") not in (None, "NoState", "Starting"):
                    return said
            if turn == 0:
                os.makedirs(folder, mode=0o700, exist_ok=True)
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(folder, "sock"))
                with open(os.path.join(folder, "log"), "wb") as log:
                    p = subprocess.Popen([os.path.join(full(a.get("bin") or PLACE + "/../tailscale"), "tailscaled"), "--tun=userspace-networking", f"--statedir={folder}", f"--socket={folder}/sock", "--port=0"],
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
                threading.Thread(target=p.wait, daemon=True).start()
            time.sleep(0.5)
        return {}

    def ask_address(self):
        """The link that makes this Spark one more of the person's devices; nothing when it already is."""
        a = self.conf.get("address") or {}
        self.fetch_programs(full(a.get("bin") or PLACE + "/../tailscale"))
        said = self.raise_door()
        if said.get("BackendState") == "Running":
            return {"ok": True, "url": self.keep_door(said).get("url")}
        if not said:
            return {"ok": False, "error": "the private network program does not start"}
        with open(os.path.join(HERE, "address", "up"), "wb") as out:
            subprocess.Popen([*self._up(a)], stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
        for _ in range(60):
            time.sleep(0.5)
            said = self.raise_door()
            if said.get("BackendState") == "Running":
                return {"ok": True, "url": self.keep_door(said).get("url")}
            if said.get("AuthURL"):
                return {"ok": True, "open": said["AuthURL"]}
        return {"ok": False, "error": "no link came"}

    @staticmethod
    def fetch_programs(folder, base="https://pkgs.tailscale.com/stable/"):
        """The two programs of the private network, from its maker, checked against the digest it publishes."""
        if all(os.access(os.path.join(folder, n), os.X_OK) for n in ("tailscale", "tailscaled")):
            return
        arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(os.uname().machine, os.uname().machine)
        with urllib.request.urlopen(base + "?mode=json", timeout=30) as r:
            name = json.loads(r.read())["Tarballs"][arch]
        with urllib.request.urlopen(base + name, timeout=300) as r:
            data = r.read()
        with urllib.request.urlopen(base + name + ".sha256", timeout=30) as r:
            if hashlib.sha256(data).hexdigest() != r.read().decode().split()[0]:
                raise OSError("what was fetched is not what its maker publishes")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for m in tar:
                n = os.path.basename(m.name)
                if m.isfile() and n in ("tailscale", "tailscaled"):
                    with open(os.path.join(folder, n + ".new"), "wb") as out:
                        shutil.copyfileobj(tar.extractfile(m), out)
                    os.chmod(os.path.join(folder, n + ".new"), 0o700)
                    os.replace(os.path.join(folder, n + ".new"), os.path.join(folder, n))

    def _up(self, a):
        folder = os.path.join(HERE, "address")
        return [os.path.join(full(a.get("bin") or PLACE + "/../tailscale"), "tailscale"), f"--socket={folder}/sock", "up", f"--hostname={a.get('name') or 'faustus-' + self.post.me.lower()}",
                *([f"--login-server={a['server']}"] if a.get("server") else []), *([f"--auth-key={a['key']}"] if a.get("key") else [])]

    def keep_door(self, said=None):
        """Up, with the apps behind it. ``{url, home}``: where the phone opens them, and whether home is on the network as seen from outside (None: not known)."""
        a, said = self.conf.get("address") or {}, said or self.raise_door()
        if said.get("BackendState") != "Running":
            self.tail = {"at": time.monotonic(), "url": "", "home": None}
            return self.tail
        name = str((said.get("Self") or {}).get("DNSName") or "").rstrip(".")
        host = (self.conf.get("url") or "").split("//")[-1].split(":")[0].split("/")[0]
        home = next((p.get("Online") for p in (said.get("Peer") or {}).values() if str(p.get("DNSName") or "").rstrip(".") == host), None)
        plain, first = a.get("plain"), self.apps[0]["port"]
        if (self.tail or {}).get("url") is None or not (self.tail or {}).get("url"):
            for port, to in [[443, first], *([x["port"], x["port"]] for x in self.core[1:])]:
                self.cli("serve", "--bg", f"--http={port}" if plain else f"--https={port}", f"http://127.0.0.1:{to}", timeout=30)
        self.tail = {"at": time.monotonic(), "url": f"http://{name}:443" if plain else f"https://{name}", "home": home}
        return self.tail

    def door(self):
        """How the phone reaches what runs here."""
        if self.post.gone(self.post.home) < 3 * self.post.look_s and self.conf.get("url"):
            return {"ok": True, "url": self.conf["url"], "through": self.post.home}      # home is on: its address leads here
        if self.conf.get("address") is None:
            return {"ok": False, "why": "no address of its own"}
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            self.keep_door()
        return {"ok": bool((self.tail or {}).get("url")), "url": (self.tail or {}).get("url") or ""}

    # ------------------------------------------------------------------ a dress rehearsal
    def rehearse(self, seconds=240.0):
        """The apps themselves, started here with the copy of this moment, in a network of their own where they reach nothing: no mail, no message, no other app."""
        t0, base = time.monotonic(), os.path.join(HERE, "try")
        shutil.rmtree(base, ignore_errors=True)
        os.makedirs(base, mode=0o700)
        how = keep.alone(base, "prometheus-relay-rehearsal")  # the same closed room where the nightly copy is tried
        if not how:
            return {"ok": None, "why": "this machine cannot start a program without a way out"}
        apps = []
        try:
            keeper = flow.Keeper(HERE)
            with keeper.alone():
                keeper.settle()
                said = keeper.said()
                for a in self.core:
                    if not os.path.isdir(os.path.join(HERE, "live", a["id"])):
                        return {"ok": False, "why": "there is no copy here"}
                    root = os.path.join(base, a["id"])
                    os.makedirs(os.path.join(root, a["data"]), mode=0o700)
                    copy_tree(os.path.join(HERE, "live", a["id"]), os.path.join(root, a["data"]))
            swap = [(full(a["root"]), os.path.join(base, a["id"])) for a in self.core]
            for a in self.core:
                r = subprocess.run(["rsync", "-a", f"--exclude=/{a['data']}", f"--exclude=/{a['data']}.*", full(a["root"]) + "/", os.path.join(base, a["id"]) + "/"], capture_output=True, text=True)
                if r.returncode:
                    return {"ok": False, "why": f"the program of {a['id']} is not here: {r.stderr[-200:]}"}

                def put(x):
                    x = full(x)
                    for was, now in swap:
                        x = x.replace(was, now)
                    return x
                apps.append({**a, "root": os.path.join(base, a["id"]), "cwd": put(a.get("cwd") or a["root"]), "cmd": [put(x) for x in a["cmd"]], "env": {**{k: put(v) for k, v in (a.get("env") or {}).items()}, "HOME": os.path.join(base, "home")}})
            dbs = [os.path.join(d, f) for a in apps for d, _s, fs in os.walk(os.path.join(a["root"], a["data"])) for f in fs if not f.endswith(flow.JOURNALS) and flow.is_db(os.path.join(d, f))]
            with ThreadPoolExecutor(4) as pool:
                bad = [f"{os.path.relpath(p, base)}: {b}" for p, b in zip(dbs, pool.map(sound, dbs)) if b]
            with open(os.path.join(base, "plan.json"), "w", encoding="utf-8") as fh:
                json.dump({"apps": apps, "seconds": seconds}, fh)
            inside = [sys.executable, os.path.join(HERE, "carry.py"), "inside", os.path.join(base, "plan.json")]
            try:
                r = subprocess.run([*how, *inside], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds + 120)
            finally:
                if how[0] == "docker":                       # left behind if the time ran out
                    subprocess.run(["docker", "rm", "-f", "prometheus-relay-rehearsal"], capture_output=True, timeout=60)
            lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
            out = json.loads(lines[-1]) if lines else {"ok": False, "why": (r.stderr or r.stdout)[-300:]}
            out.update(databases=len(dbs), damaged=bad, copy_at=said.get("at"), seconds=round(time.monotonic() - t0, 1), at=self.post.wall())
            out["ok"] = bool(out.get("ok") and not bad)
            save("tried.json", out)
            return out
        finally:
            shutil.rmtree(base, ignore_errors=True)


def inside(plan):
    """In the network with nothing in it: start, ask, stop."""
    with contextlib.suppress(PermissionError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:      # the loopback of a new network is born off; a container's is on
        fcntl.ioctl(s, 0x8914, struct.pack("16sh", b"lo", 1))
    ways = open("/proc/net/route", encoding="ascii").read().splitlines()[1:]
    if ways:                                                 # never with real data and a way out
        print(json.dumps({"ok": None, "why": "there is a way out of here"}))
        return
    with open(plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    os.environ["RELAY_DIR"] = here = os.path.dirname(plan["apps"][0]["root"])
    import ground
    ground.HERE = here
    os.makedirs(os.path.join(here, "home"), exist_ok=True)
    hands, rows, t0 = ground.Own({}), {}, time.monotonic()
    try:
        for a in plan["apps"]:
            bad = hands.start(a)
            if bad:
                rows[a["id"]] = {"ok": False, "why": bad}
        while time.monotonic() - t0 < plan["seconds"] and len(rows) < len(plan["apps"]):
            for a in plan["apps"]:
                if a["id"] in rows:
                    continue
                if healthy(a):
                    rows[a["id"]] = {"ok": True, "seconds": round(time.monotonic() - t0, 1)}
                elif not hands.running(a):
                    rows[a["id"]] = {"ok": False, "why": "it closed", "log": open(os.path.join(here, "logs", a["id"] + ".log"), encoding="utf-8", errors="replace").read()[-600:]}
            time.sleep(0.5)
    finally:
        for a in plan["apps"]:
            hands.stop(a, 15)
    print(json.dumps({"ok": len(rows) == len(plan["apps"]) and all(r["ok"] for r in rows.values()), "apps": rows}))


if __name__ == "__main__" and sys.argv[1:2] == ["inside"]:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    inside(sys.argv[2])
