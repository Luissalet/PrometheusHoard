"""An invented cluster for the demo (``PROMETHEUS_FAKE=1``) and the tests: three Sparks that live in a temporary folder.

Files are real files under ``<root>/<node>/`` shown to the app as ``/home/demo/...``; the helper scripts that only read files
(``models``, ``fsops``) really run, with paths translated; probes, jobs, docker and power commands are simulated. Nothing here touches
the network or another computer."""

from __future__ import annotations

import json
import math
import queue
import os
import random
import shutil
import stat as statmod
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from .transport import RunResult, remote_script

HOME = "/home/demo"


class LocalSFTP:
    """The subset of paramiko's SFTPClient the app uses, over a local folder that plays ``/``."""

    def __init__(self, root: Path):
        self.root = root

    def _p(self, path: str) -> Path:
        path = path if path.startswith("/") else HOME + "/" + path
        parts = [p for p in path.split("/") if p not in ("", ".")]
        out: list[str] = []
        for p in parts:
            if p == "..":
                if out:
                    out.pop()
            else:
                out.append(p)
        return self.root.joinpath(*out) if out else self.root

    def normalize(self, path: str) -> str:
        return HOME if path in (".", "") else path

    def _attr(self, p: Path, name: str, follow: bool = True):
        import paramiko

        st = p.stat() if follow else p.lstat()
        a = paramiko.SFTPAttributes.from_stat(st, name)
        return a

    def listdir_attr(self, path: str):
        p = self._p(path)
        if not p.exists():
            raise FileNotFoundError(path)
        if not p.is_dir():
            raise OSError(f"{path} is not a folder")
        return [self._attr(c, c.name, follow=False) for c in sorted(p.iterdir())]

    def listdir(self, path: str):
        p = self._p(path)
        if not p.exists():
            raise FileNotFoundError(path)
        return sorted(c.name for c in p.iterdir())

    def stat(self, path: str):
        p = self._p(path)
        if not p.exists():
            raise FileNotFoundError(path)
        return self._attr(p, p.name)

    def lstat(self, path: str):
        p = self._p(path)
        if not p.exists() and not p.is_symlink():
            raise FileNotFoundError(path)
        return self._attr(p, p.name, follow=False)

    def open(self, path: str, mode: str = "rb"):
        p = self._p(path)
        if "r" in mode and not p.exists():
            raise FileNotFoundError(path)
        return open(p, mode)

    def mkdir(self, path: str, mode: int = 0o755):
        self._p(path).mkdir()

    def rename(self, src: str, dst: str):
        self._p(src).rename(self._p(dst))

    posix_rename = rename

    def chmod(self, path: str, mode: int):
        os.chmod(self._p(path), mode)

    def remove(self, path: str):
        self._p(path).unlink()


class FakeWorld:
    """State shared by the fake nodes: running jobs, servers that answer, a clock."""

    def __init__(self, root: Optional[Path] = None, *, job_s: float = 2.0):
        self.root = root or Path(tempfile.mkdtemp(prefix="prometheus-demo-"))
        self.job_s = job_s
        self.jobs: dict[str, dict[str, Any]] = {}
        self.serving: dict[str, set[str]] = {}       # recipe -> nodes where start.sh ran
        self.lock = threading.RLock()
        self.commands: list[tuple[str, str]] = []    # (node, command) for the tests
        self.wol: list[str] = []
        self.desktop: dict[str, dict[str, Any]] = {}   # node -> {installed, running, password, viewers}: the invented remote desktops
        self.power: dict[str, str] = {}              # node -> "off" | "asleep"
        self.started = time.time()
        self.served_since: dict[str, float] = {}     # recipe -> when its servers came up (the "uptime" of the metrics counters)
        self.drafters = ("glm",)                     # served models whose metrics include speculative decoding
        self.pc_address = PC_ADDRESS                 # this PC as the invented servers see it
        self.backfill_s = 3 * 3600.0                 # how long the invented containers had been logging when the recipe was started here
        self.psutil = FakePsutil(self)
        self.kernel_log: dict[str, list[str]] = {}   # node -> `journalctl -k -o short-iso` lines the invented Spark has (the tests and the demo can add some)
        self.temps: dict[str, float] = {}            # node -> GPU temperature the invented Spark reports instead of the computed one
        self.throttled: set[str] = set()             # nodes whose GPU says it lowers its clocks because of heat
        self.workshop: dict[str, dict[str, Any]] = {}   # node -> {state, uses, notice, bell}: what the invented workshop folders hold
        self.mute = False                            # the invented model is up but does not answer the workshop's question
        self.mood = ""                               # what is wrong with the invented model's answers: garbage, silent, wrong
        self.asked: list[str] = []                   # what each question of the house got
        self.pushes: list[dict[str, Any]] = []       # messages the invented phone has received
        self.home: dict[str, Any] = {}               # what the invented family says of itself, over the defaults (see _op_house)
        self._streams = 0                            # streaming completions in flight, to slow the invented decode down

    recipe_source = None   # set by the app: a callable returning the recipes (name, port, nodes, served_model_name, max_model_len)

    def recipes_meta(self) -> dict[str, dict[str, Any]]:
        out = {}
        for r in (self.recipe_source() if self.recipe_source else []):
            if "invalid" not in r:
                out[r["name"]] = {"port": r["port"], "nodes": r["nodes"], "served": r["served_model_name"], "max_len": r["max_model_len"]}
        return out

    def http(self, url: str, timeout: float = 2.0) -> tuple[int, Any]:
        """http://<host>:<port>/... — the recipe on that port answers when its start.sh ran on all its nodes."""
        meta = self.recipes_meta()
        with self.lock:
            for recipe, nodes in self.serving.items():
                m = meta.get(recipe)
                if m and f":{m['port']}/" in url and set(m["nodes"]) <= nodes:
                    return 200, {"object": "list", "data": [{"id": m["served"], "max_model_len": m["max_len"]}]}
        return 0, "connection refused"

    def resolve(self, host: str) -> set[str]:
        """The invented address of a server host name (documentation range)."""
        return {f"198.51.100.{100 + sum(host.encode()) % 100}"}

    def http_text(self, url: str, timeout: float = 2.0) -> tuple[int, str]:
        """Text pages of a server (``/metrics``): Prometheus counters that grow with the time the recipe has been up."""
        from urllib.parse import urlsplit

        meta = self.recipes_meta()
        path = urlsplit(url).path
        with self.lock:
            for recipe, nodes in self.serving.items():
                m = meta.get(recipe)
                if m and f":{m['port']}/" in url and set(m["nodes"]) <= nodes:
                    if path != "/metrics":
                        return 404, "not found"
                    return 200, fake_metrics(m["served"], time.time() - self.served_since.get(recipe, self.started),
                                             drafter=any(m["served"].startswith(d) for d in self.drafters), seed=m["port"])
        return 0, "connection refused"


    def ask(self, base_url: str, model: str, question: str) -> dict[str, Any]:
        """The answer of the invented model to the workshop's question."""
        code, _ = self.http(base_url + "/models")
        if code != 200 or self.mute:
            return {"ok": False, "error": "no answer (demo)"}
        return {"ok": True, "text": "listo", "seconds": 0.4}

    def quiz(self, base_url: str, model: str, **_: Any) -> dict[str, Any]:
        """The answer of the invented model to the question of the house: ``mood`` is what is wrong with it, "" when nothing is."""
        code, _body = self.http(base_url + "/models")
        kind = "refused" if code != 200 else self.mood or "ok"
        self.asked.append(kind)
        return {"kind": kind, "text": "85" if kind == "ok" else "", "first_s": 0.3, "seconds": 0.4, "tokens": 2, "expected": "85", **({} if kind == "ok" else {"error": f"{kind} (demo)"})}

    def phone(self, keys: dict[str, Any], message: dict[str, Any], **how: Any) -> dict[str, Any]:
        """The invented phone keeps what it gets; without internet it gets nothing."""
        if self.home.get("net") is False:
            return {"ok": False, "offline": True, "results": [{"phone": "demo", "ok": False, "status": 0, "gone": False}]}
        self.pushes.append({**message, **how})
        return {"ok": True, "offline": False, "results": [{"phone": "demo", "ok": True, "status": 201, "gone": False}]}

    def relay_view(self, host: str, port: int, timeout: float = 3.0) -> dict[str, Any]:
        """What the invented posts say of themselves (relay/): Spark 3 has the apps until ``relay_do`` moves them."""
        now, term = time.time(), self.home.setdefault("relay", {"n": 1, "holder": "Spark3", "since": time.time() - 86_400, "why": "first", "served": True})
        name = "Spark" + host[-1]
        out = {"me": name, "role": "home" if host == "spark3" else "stand", "at": now, "term": term, "phase": "", "why": ""}
        if host == "spark3":
            out["flows"] = {f"Spark{i}": {"at": now - 6, "kit": now - 3600, "error": ""} for i in (1, 2)}
        else:
            out["copy"] = {"at": now - 6, "until": now - 6 - 5 * int(host[-1]), "tried": self.home.get("tried"), "tried_ok": True if self.home.get("tried") else None}
            out["address"] = f"https://faustus-{name.lower()}.example.ts.net" if self.home.get("doors") else ""
        return out

    def relay_do(self, node: Any, command: str) -> dict[str, Any]:
        what, *more = command.split(maxsplit=1)
        if what == "rehearse":
            self.home["tried"] = time.time()
            return {"ok": True, "apps": {"faustus": {"ok": True, "seconds": 21.0}, "hermes": {"ok": True, "seconds": 3.0}}, "databases": 41, "damaged": [], "seconds": 34.0}
        if what == "address":                                    # the person accepts at once: the next reading has it
            self.home["doors"] = True
            return {"ok": True, "open": "https://login.example/" + node.id}
        term = self.home.setdefault("relay", self.relay_view("spark3", 0)["term"])
        to = ((more[0].strip("'") if more else "") or "Spark1") if what == "move" else "Spark3"
        self.home["relay"] = {"n": term["n"] + 1, "holder": to, "since": time.time(), "why": "moved" if what == "move" else "back", "served": True, "ready": time.time()}
        return {"ok": True, "to": to}

    # ------------------------------------------------------------------ chat completions (the speed card)
    def speed_transport(self) -> Any:
        """An httpx transport that answers streaming chat completions of the running invented servers, a little slower the more streams are open."""
        return httpx.MockTransport(self._speed_handler)

    async def _speed_handler(self, request: Any) -> Any:
        meta = self.recipes_meta()
        url = str(request.url)
        match = None
        with self.lock:
            for recipe, nodes in self.serving.items():
                m = meta.get(recipe)
                if m and f":{m['port']}/" in url and set(m["nodes"]) <= nodes:
                    match = m
        if match is None or not url.endswith("/chat/completions") or request.method != "POST":
            return httpx.Response(404 if match else 503, json={"error": {"message": "not available (demo)"}})
        body = json.loads(request.content or b"{}")
        if not body.get("stream"):
            return httpx.Response(400, json={"error": {"message": "the demo only streams"}})
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_FakeStream(self, match["served"], body))


class _FakeStream(httpx.AsyncByteStream):
    """Server-sent events of one invented completion: reasoning first, then the answer, then ``usage`` and ``[DONE]``."""

    def __init__(self, world: "FakeWorld", model: str, body: dict[str, Any]):
        self.world, self.model, self.body = world, model, body

    async def __aiter__(self):
        import asyncio

        n = int(self.body.get("max_tokens") or 64)
        usage = bool((self.body.get("stream_options") or {}).get("include_usage"))
        with self.world.lock:
            self.world._streams += 1
            active = self.world._streams
        try:
            await asyncio.sleep(0.02 + 0.004 * active)                       # prefill: the first token waits for the batch
            for i in range(n):
                if i:
                    await asyncio.sleep(0.0012 * (1 + self.world._streams / 8))
                key = "reasoning_content" if i < 12 else "content"
                chunk = {"id": "cmpl-demo", "object": "chat.completion.chunk", "model": self.model,
                         "choices": [{"index": 0, "delta": {key: f"w{i} "}, "finish_reason": None}]}
                yield f"data: {json.dumps(chunk)}\n\n".encode()
            end = {"id": "cmpl-demo", "object": "chat.completion.chunk", "model": self.model, "choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]}
            yield f"data: {json.dumps(end)}\n\n".encode()
            if usage:
                tail = {"id": "cmpl-demo", "object": "chat.completion.chunk", "model": self.model, "choices": [],
                        "usage": {"prompt_tokens": 40, "completion_tokens": n, "total_tokens": 40 + n}}
                yield f"data: {json.dumps(tail)}\n\n".encode()
            yield b"data: [DONE]\n\n"
        finally:
            with self.world.lock:
                self.world._streams -= 1

    async def aclose(self) -> None:
        return None


PC_ADDRESS = "192.0.2.10"
# who asks the invented servers: (address, method, path, status, every N seconds, offset, only on servers whose port is even)
CLIENT_TRAFFIC = (
    (PC_ADDRESS, "POST", "/v1/chat/completions", 200, 20, 3, False),
    (PC_ADDRESS, "POST", "/v1/responses", 200, 95, 11, False),
    (PC_ADDRESS, "GET", "/v1/models", 200, 60, 7, False),
    (PC_ADDRESS, "GET", "/metrics", 200, 10, 1, False),
    ("192.0.2.20", "GET", "/v1/models", 200, 30, 5, False),
    ("192.0.2.30", "POST", "/v1/messages", 200, 47, 13, False),
    ("192.0.2.30", "POST", "/v1/messages", 400, 311, 17, False),
    ("198.51.100.7", "POST", "/v1/embeddings", 200, 15, 2, True),
    ("198.51.100.7", "POST", "/v1/completions", 200, 120, 9, True),
    ("198.51.100.231", "GET", "/health", 200, 30, 4, True),
    ("127.0.0.1", "GET", "/health", 200, 10, 6, False),
    ("127.0.0.1", "GET", "/metrics", 200, 10, 8, False),
)
_REASON = {200: "OK", 400: "Bad Request", 404: "Not Found"}


def fake_access_lines(port: int, since_ns: int, now: float, up_since: float, limit: int = 20000) -> list[str]:
    """The uvicorn access lines (with docker's ``--timestamps`` stamp) the invented server of ``port`` wrote after ``since_ns``."""
    from datetime import datetime, timezone

    rows = []
    for ip, method, path, code, every, offset, even_only in CLIENT_TRAFFIC:
        if even_only and port % 2:
            continue
        first = max(since_ns / 1e9, up_since)
        k = max(0, math.ceil((first - offset) / every))
        while offset + k * every <= now:
            t = offset + k * every
            if int(t * 1e9) > since_ns:
                rows.append((t, ip, method, path, code, k))
            k += 1
    rows.sort()
    out = []
    for t, ip, method, path, code, k in rows[-limit:]:
        sec, frac = divmod(int(round(t * 1e9)), 10**9)
        stamp = datetime.fromtimestamp(sec, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{frac:09d}Z"
        out.append(f'{stamp} INFO:     {ip}:{40000 + k % 20000} - "{method} {path} HTTP/1.1" {code} {_REASON.get(code, "OK")}')
    return out


class FakePsutil:
    """The part of psutil the app uses, for an invented PC: a few programs hold connections to each running server."""

    class Error(Exception):
        pass

    class AccessDenied(Error):
        pass

    class NoSuchProcess(Error):
        pass

    PROGRAMS = {  # pid -> (name, command line, folder, connections per server)
        4120: ("python.exe", ["python", "-m", "galton_hoard"], "C:/hoards/galton", 2),
        5532: ("python.exe", ["python", "app.py"], "C:/work/faustus", 3),
        6104: ("node.exe", ["node", "C:/tools/codex/bin/codex.js"], "C:/work", 1),
        7210: ("python.exe", ["python", "-m", "prospero_hoard"], "C:/hoards/prospero", 1),
    }
    HIDDEN = 9999       # a program of another user: its connections are visible, its details are not

    def __init__(self, world: "FakeWorld"):
        self.world = world

    def net_connections(self, kind: str = "tcp") -> list[Any]:
        from types import SimpleNamespace as NS

        conns = []
        meta = self.world.recipes_meta()
        with self.world.lock:
            running = {r: n for r, n in self.world.serving.items() if r in meta and set(meta[r]["nodes"]) <= n}
        for recipe in running:
            m = meta[recipe]
            ip = sorted(self.world.resolve(f"spark-{m['nodes'][0]}.local"))[0]
            for pid, (_, _, _, n) in self.PROGRAMS.items():
                for i in range(n):
                    conns.append(NS(status="ESTABLISHED", raddr=(ip, m["port"]), laddr=(self.world.pc_address, 50000 + pid % 1000 + i), pid=pid))
            conns.append(NS(status="ESTABLISHED", raddr=(ip, m["port"]), laddr=(self.world.pc_address, 59000), pid=self.HIDDEN))
            conns.append(NS(status="TIME_WAIT", raddr=(ip, m["port"]), laddr=(self.world.pc_address, 59001), pid=None))
        return conns

    def Process(self, pid: int) -> Any:  # noqa: N802 - psutil's own name
        outer = self

        class P:
            def _row(self) -> tuple:
                if pid == outer.HIDDEN:
                    raise outer.AccessDenied(pid)
                if pid not in outer.PROGRAMS:
                    raise outer.NoSuchProcess(pid)
                return outer.PROGRAMS[pid]

            def name(self) -> str:
                return self._row()[0]

            def cmdline(self) -> list[str]:
                return list(self._row()[1])

            def cwd(self) -> str:
                return self._row()[2]

        return P()


# a request every 20 s that streams for 12 s at ~40 tokens/s; its prompt (1800 tokens, 1200 of them cached) is read in the first 2 s
CYCLE_S, ACTIVE_S, PROMPT_S = 20.0, 12.0, 2.0
TTFT_LE = [0.001, 0.005, 0.01, 0.02, 0.04, 0.06, 0.08, 0.1, 0.25, 0.5, 0.75, 1.0, 2.5, 5.0, 7.5, 10.0, 20.0, 40.0, 80.0]
ITL_LE = [0.01, 0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 2.5, 5.0, 7.5, 10.0, 20.0, 40.0, 80.0]
E2E_LE = [0.3, 0.5, 0.8, 1.0, 1.5, 2.0, 2.5, 5.0, 10.0, 15.0, 20.0, 30.0, 40.0, 50.0, 60.0]


def _histogram(name: str, labels: str, edges: list[float], share: dict[float, float], count: int, mean: float) -> list[str]:
    """Prometheus lines of a histogram whose ``count`` observations fall in the buckets named by ``share`` (upper edge -> fraction)."""
    lines = [f"# HELP {name} Histogram (demo).", f"# TYPE {name} histogram"]
    acc = 0.0
    for le in edges:
        acc += share.get(le, 0.0)
        lines.append(f'{name}_bucket{{{labels},le="{le}"}} {int(round(count * min(acc, 1.0)))}')
    lines.append(f'{name}_bucket{{{labels},le="+Inf"}} {count}')
    lines.append(f"{name}_count{{{labels}}} {count}")
    lines.append(f"{name}_sum{{{labels}}} {count * mean:.4f}")
    lines.append(f"{name}_created{{{labels}}} 1.7e9")
    return lines


def fake_metrics(model: str, up_s: float, *, drafter: bool = False, seed: int = 0) -> str:
    """The Prometheus page of a vLLM server that has been up ``up_s`` seconds (invented, deterministic)."""
    cycles, rem = divmod(max(up_s, 0.0), CYCLE_S)
    cycles = int(cycles)
    active_now = rem < ACTIVE_S
    rate = 36.0 + seed % 9
    gen = int(rate * (cycles * ACTIVE_S + min(rem, ACTIVE_S)))
    read = min(1.0, rem / PROMPT_S) if active_now else 1.0
    prompt = int(1800 * (cycles + read))
    cached = int(1200 * (cycles + read))
    done = cycles
    running = 1 if active_now else 0
    if active_now and rem > ACTIVE_S * 0.6:
        running = 2
    waiting = 1 if active_now and rem < 1.5 else 0
    kv = (0.006 + 0.05 * (rem / ACTIVE_S)) if active_now else 0.004
    lab = f'engine="0",model_name="{model}"'
    lines = ["# HELP python_gc_objects_collected_total Objects collected during gc", "# TYPE python_gc_objects_collected_total counter",
             'python_gc_objects_collected_total{generation="0"} 4021.0', "process_cpu_seconds_total 91.2"]

    def gauge(name: str, value: float) -> None:
        lines.extend([f"# HELP vllm:{name} Gauge (demo).", f"# TYPE vllm:{name} gauge", f"vllm:{name}{{{lab}}} {value}"])

    def counter(name: str, value: int) -> None:
        lines.extend([f"# HELP vllm:{name} Counter (demo).", f"# TYPE vllm:{name} counter", f"vllm:{name}_total{{{lab}}} {float(value)}",
                      f"vllm:{name}_created{{{lab}}} 1.7e9"])

    lines.extend(["# HELP vllm:cache_config_info Information of the cache configuration.", "# TYPE vllm:cache_config_info gauge",
                  f'vllm:cache_config_info{{{lab},block_size="16",cache_dtype="auto",gpu_memory_utilization="0.8",num_cpu_blocks="None",'
                  f'num_gpu_blocks="{int(262144 + seed % 7)}"}} 1.0'])
    gauge("num_requests_running", float(running))
    gauge("num_requests_waiting", float(waiting))
    gauge("kv_cache_usage_perc", round(kv, 5))
    gauge("engine_sleep_state", 0.0)
    counter("generation_tokens", gen)
    counter("prompt_tokens", prompt)
    counter("prompt_tokens_cached", cached)
    counter("num_preemptions", 0)
    lines.extend(["# TYPE vllm:request_success_total counter",
                  f'vllm:request_success_total{{{lab},finished_reason="stop"}} {float(done)}',
                  f'vllm:request_success_total{{{lab},finished_reason="length"}} 0.0'])
    if drafter:
        drafts = int(gen / 4.35)
        dtok = int(drafts * 5.69)
        accepted = int(dtok * 0.588)
        counter("spec_decode_num_drafts", drafts)
        counter("spec_decode_num_draft_tokens", dtok)
        counter("spec_decode_num_accepted_tokens", accepted)
        lines.append("# TYPE vllm:spec_decode_num_accepted_tokens_per_pos_total counter")
        for pos in range(3):
            lines.append(f'vllm:spec_decode_num_accepted_tokens_per_pos_total{{{lab},position="{pos}"}} {float(int(accepted * (0.5 - 0.15 * pos)))}')
    lines += _histogram("vllm:time_to_first_token_seconds", lab, TTFT_LE, {0.5: 0.7, 0.75: 0.25, 1.0: 0.05}, done, 0.42)
    lines += _histogram("vllm:inter_token_latency_seconds", lab, ITL_LE, {0.025: 0.3, 0.05: 0.7}, gen, 0.031)
    lines += _histogram("vllm:e2e_request_latency_seconds", lab, E2E_LE, {15.0: 0.8, 20.0: 0.2}, done, 14.0)
    lines += _histogram("vllm:request_queue_time_seconds", lab, TTFT_LE, {0.001: 0.9, 0.01: 0.1}, done, 0.002)
    lines += _histogram("vllm:request_prefill_time_seconds", lab, TTFT_LE, {0.5: 0.8, 0.75: 0.2}, done, 0.35)
    return "\n".join(lines) + "\n"


def seed(world: FakeWorld, node_id: str) -> Path:
    base = world.root / node_id
    home = base / HOME.strip("/")
    if home.exists():
        return base
    (home / "models").mkdir(parents=True)
    (home / "sparks" / "recipes").mkdir(parents=True)
    (home / "Documentos").mkdir()
    (home / "Documentos" / "notas.md").write_text("# Notas\n\nCluster de prueba.\n", encoding="utf-8")
    (home / "scripts").mkdir()
    (home / "scripts" / "hola.sh").write_text("#!/bin/bash\necho hola\n", encoding="utf-8")
    (base / "etc").mkdir()
    (base / "etc" / "hostname").write_text(f"spark-{node_id}\n")
    models = {"spark1": [("glm-5.3-flash-nvfp4", "Glm5NextForConditionalGeneration", "glm5_next", 1048576, "modelopt")],
              "spark3": [("qwen3.8-27b-nvfp4", "Qwen3_8ForConditionalGeneration", "qwen3_8", 262144, "compressed-tensors")]}.get(node_id, [])
    for name, arch, mtype, ctx, quant in models:
        d = home / "models" / name
        d.mkdir()
        (d / "config.json").write_text(json.dumps({"architectures": [arch], "model_type": mtype, "max_position_embeddings": ctx,
                                                   "quantization_config": {"quant_method": quant}}), encoding="utf-8")
        (d / "model-00001-of-00002.safetensors").write_bytes(b"\0" * 4096)
        (d / "model-00002-of-00002.safetensors").write_bytes(b"\0" * 2048)
        (d / ".prometheus.json").write_text(json.dumps({"repo": f"demo/{name}"}))
    return base


class FakeTransport:
    def __init__(self, node_id: str, world: FakeWorld, index: int = 0):
        self.node_id = node_id
        self.world = world
        self.index = index
        self.base = seed(world, node_id)
        self.sftp_lock = threading.RLock()
        self._sftp = LocalSFTP(self.base)

    def target(self) -> dict[str, Any]:
        return {"alias": self.node_id, "hostname": f"spark-{self.node_id}.local", "user": "demo", "port": 22, "key_files": []}

    def sftp(self) -> LocalSFTP:
        self._check_on()
        return self._sftp

    def close(self) -> None:
        pass

    def reset(self) -> None:
        pass

    def _check_on(self) -> None:
        from .errors import SparkError

        state = self.world.power.get(self.node_id)
        if state:
            raise SparkError("unreachable", f"{self.node_id} is {state} (demo).")

    # ----------------------------------------------------------------- commands
    def run(self, command: str, *, timeout: float = 30.0, stdin: Optional[str] = None) -> RunResult:
        self._check_on()
        with self.world.lock:
            self.world.commands.append((self.node_id, command))
        if stdin and stdin.startswith("# prometheus:"):
            op = stdin.split("\n", 1)[0].split(":", 1)[1].strip()
            import shlex

            args = json.loads(shlex.split(command)[2]) if command.startswith("python3 - ") else {}
            return RunResult(0, json.dumps(getattr(self, f"_op_{op}")(args)), "")
        if "systemctl" in command:
            verb = next((v for v in ("poweroff", "reboot", "suspend") if f"systemctl {v}" in command), "")
            self.world.power[self.node_id] = {"poweroff": "off", "reboot": "restarting", "suspend": "asleep"}.get(verb, "off")
            if verb == "reboot":
                threading.Timer(3.0, lambda: self.world.power.pop(self.node_id, None)).start()
            return RunResult(0, "SUDO\n", "")
        if command.startswith("loginctl"):
            return RunResult(0, "", "")
        if "vncpasswd" in command and " -f " in command:
            with self.world.lock:
                self.world.desktop.setdefault(self.node_id, {})["password"] = (stdin or "").strip()
            return RunResult(0, "", "")
        if command.startswith("docker"):
            return RunResult(0, "vLLM server ready (demo)\n", "")
        if command.startswith("journalctl -k"):
            with self.world.lock:
                lines = list(self.world.kernel_log.get(self.node_id, []))
            clock = time.strftime("%Y-%m-%d %H:%M:%S")
            return RunResult(0, "\n".join(lines + ["@@RC=0", f"@@NOW={clock}"]) + "\n", "")
        return RunResult(0, "", "")

    def _local(self, path: str) -> str:
        return str(self._sftp._p(path))

    def _remote(self, local: str) -> str:
        rel = os.path.relpath(local, self.base).replace(os.sep, "/")
        return "/" + rel if rel != "." else "/"

    def _run_real(self, op: str, args: dict[str, Any]) -> Any:
        res = subprocess.run([sys.executable, "-", json.dumps(args)], input=remote_script(op), capture_output=True, text=True,
                             env={**os.environ, "HOME": self._local(HOME), "USERPROFILE": self._local(HOME)}, timeout=60)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def _op_models(self, args: dict[str, Any]) -> Any:
        args = {**args, "dirs": [self._local(d.replace("~", HOME, 1)) for d in args.get("dirs", [])], "hf_cache": False}
        out = self._run_real("models", args)
        for m in out["models"]:
            m["path"] = self._remote(m["path"])
        return out

    def _op_fsops(self, args: dict[str, Any]) -> Any:
        mapped = dict(args)
        for key in ("path", "dest"):
            if key in mapped:
                mapped[key] = self._local(mapped[key])
        if "paths" in mapped:
            mapped["paths"] = [self._local(p) for p in mapped["paths"]]
        out = self._run_real("fsops", mapped)
        if "sizes" in out:
            out["sizes"] = {args["paths"][i]: v for i, v in enumerate(out["sizes"].values())}
        for h in out.get("hits", []):
            h["path"] = self._remote(h["path"])
        if "copied" in out:
            out["copied"] = [self._remote(p) for p in out["copied"]]
        return out

    def _op_probe(self, args: dict[str, Any]) -> Any:
        t = time.time()
        phase = t / 7.0 + self.index
        busy = any(self.node_id in nodes for nodes in self.world.serving.values())
        util = (55 + 40 * math.sin(phase)) if busy else (3 + 2 * random.random())
        used = (96 if busy else 6) * 1024**3 + int(2 * 1024**3 * random.random())
        total = 121 * 1024**3
        base = int((t - self.world.started) * 1e9)
        counters = [base // 10 + int(util * 1e6), 0, base // 50, base // 4, 1000, 0, 100, 0, 0, 0]
        net = {}
        fabric = {"spark1": ["10.100.32.2", "10.100.33.2", "10.100.36.1", "10.100.37.1"],
                  "spark2": ["10.100.36.2", "10.100.37.2", "10.100.34.2", "10.100.35.2"],
                  "spark3": ["10.100.34.1", "10.100.35.1", "10.100.32.1", "10.100.33.1"]}.get(self.node_id, [])
        for i, (name, ip) in enumerate(zip(["enp1s0f0np0", "enP2p1s0f0np0", "enp1s0f1np1", "enP2p1s0f1np1"], fabric)):
            flow = int((t - self.world.started) * (2e9 if busy else 1e5))
            net[name] = {"rx": flow + i, "tx": flow + 2 * i, "speed_mbps": 200000, "v4": [ip + "/24"], "up": True, "mtu": 9000, "fabric": True,
                         "mac": f"4c:bb:47:ea:c7:0{i}"}
        net["enP7s7"] = {"rx": int((t - self.world.started) * 2e5), "tx": int((t - self.world.started) * 1e5), "speed_mbps": 10000,
                         "v4": [f"198.51.100.{230 + self.index}/24"], "up": True, "mtu": 1500, "fabric": False, "mac": f"30:c5:99:00:00:0{self.index}"}
        servers = []
        for recipe, nodes in self.world.serving.items():
            meta = self.world.recipes_meta().get(recipe)
            if meta and self.node_id in nodes:
                servers.append({"pid": 4242, "cmd": f"python3 -m vllm.entrypoints.openai.api_server --model /models/x --served-model-name {meta['served']} "
                                f"--port {meta['port']} --max-model-len {meta['max_len'] or 0} --tensor-parallel-size {len(meta['nodes'])}", "rss": 2 * 1024**3})
        home = self._local(HOME)
        st = shutil.disk_usage(home)
        return {
            "time": t, "hostname": f"spark-{self.node_id}", "kernel": "6.17.0-demo", "arch": "aarch64", "uptime_s": t - self.world.started + 3600,
            "home": HOME, "user": "demo", "os": "Ubuntu 24.04 LTS (demo)",
            "cpu": {"counters": counters, "per_core": [counters] * 4, "cores": 20, "load": [0.4, 0.3, 0.2], "temp_c": 41.0 + util / 5},
            "memory": {"total": total, "available": total - used, "free": total - used, "cached": 2 * 1024**3, "swap_total": 0, "swap_free": 0},
            "gpu": {"gpus": [{"name": "NVIDIA GB10", "util": round(util, 1), "temp_c": self.world.temps.get(self.node_id, 38 + util / 3),
                              "thermal_throttle": self.node_id in self.world.throttled, "power_w": 12 + util, "power_limit_w": None,
                              "clock_mhz": 2400 if busy else 600, "clock_max_mhz": 3000, "mem_used_mb": None, "mem_total_mb": None,
                              "pstate": "P0", "driver": "580.178.04"}],
                    "apps": [{"pid": 4242, "name": "python3", "mem_mb": 90_000}] if busy else []},
            "disks": [{"path": "/", "total": 4_000_000_000_000, "free": 3_700_000_000_000 - (st.used % 10**9)}],
            "net": net, "top": [{"pid": 4242, "rss": 2 * 1024**3, "cmd": "python3 -m vllm ...", "gpu": busy}] if busy else [],
            "servers": servers, "containers": [{"id": "abc123", "name": f"demo-{r}", "image": "vllm/vllm-openai:demo", "status": "Up 3 minutes",
                                                "labels": "", "ports": "", "command": ""} for r, n in self.world.serving.items() if self.node_id in n],
            "docker": True,
        }

    def _op_house(self, args: dict[str, Any]) -> Any:
        """The family's services on the third invented Spark, and what the house does to them."""
        home, now, lives = self.world.home, time.time(), self.node_id == "spark3"
        units = home.setdefault("units", {})
        op = args.get("op", "look")
        if op == "mend":
            home.setdefault("mended", []).append((self.node_id, args.get("what"), args.get("unit", "")))
            if args.get("what") in ("restart", "start") and not home.get("stubborn"):
                units[args["unit"]] = {"since": now - 600}
            if args.get("what") == "door" and not home.get("stubborn"):
                home.pop("door", None)
            return {"ok": True, "error": "", "freed": 0}
        if op == "clean":
            if args.get("do"):
                home.setdefault("mended", []).append((self.node_id, "clean", ""))
            return {"rows": [{"id": "builds", "bytes": 12_000_000_000}], "bytes": 12_000_000_000, "done": bool(args.get("do"))}
        if op == "sizes":
            return {"rows": {"~/models/demo": 150_000_000_000}, "complete": True}
        if op == "pulse":
            home.setdefault("pulses", []).append((self.node_id, args["pulse"]))
            return {"ok": True}
        services = []
        for name, title, port, memory in (("faustus", "Faustus", 7000, 1_900_000_000), ("hermes", "Hermes's Hoard", 5221, 420_000_000), ("prometheus", "Prometheus's Hoard", 5205, 180_000_000)) if lives else ():
            row = {"id": name, "title": title, "state": "active", "sub": "running", "result": "success", "restarts": 0, "pid": 100 + port, "memory": memory, "swap": 0, "memory_max": 6 * 2**30, "exit": 0,
                   "since": now - 86_400, "stopped": None, "enabled": "enabled", "folder": f"{HOME}/family/{name}", "cmd": [], "env": {}, "port": port, "health": {"code": 200, "ms": 9, "json": {}}}
            services.append({**row, **units.get(name, {})})
        door = {"state": "Running", "online": True, "name": "spark3.demo.ts.net", "expires": now + 140 * 86_400, "health": [], "phones": [{"name": "Pixel", "expires": now + 90 * 86_400, "seen": now - 600, "online": True}],
                "doors": [{"host": "spark3.demo.ts.net", "port": p, "to": f"http://127.0.0.1:{t}", "cert_days": 61.0, "error": ""} for p, t in ((443, 7000), (5205, 5205), (5221, 5221))]}
        up = now - self.world.started + 3600 if self.node_id not in home.get("booted", {}) else now - home["booted"][self.node_id]
        total = 4_000_000_000_000
        out = {"host": f"spark-{self.node_id}", "boot": f"boot-{home.get('booted', {}).get(self.node_id, 0)}", "up_s": up, "clock": {"now": now, "synced": True},
               "disks": [{"path": "/", "total": total, "free": home.get("free", {}).get(self.node_id, total * 0.6), "files_free": 200_000_000, "files": 240_000_000, "read_only": False}],
               "heat": {"temp_c": 61.0, "sensor": "demo"}, "memory": {"total": 121 * 1024**3, "available": home.get("available", 9 * 1024**3), "swap_total": 16 * 1024**3, "swap_free": 14 * 1024**3},
               "services": services, "trip": home.get("trip") if lives else None,
               "cool": home.get("cool", {}).get(self.node_id, {"level": 0, "board_c": 61.0, "gpu_c": 55.0, "gpu_mhz": None, "cpu_share": 1.0, "clocks": True, "since": None, "last": None, "peak_c": 61.0, "at": now, "paused": 0, "alive": True})}
        if args.get("boot") and args["boot"] != out["boot"]:
            out["last_end"] = {"ordered": False, "at": now - up - 30}
        if args.get("net"):
            online = home.get("net") is not False
            out["net"] = {"gateway": "198.51.100.1", "router": True, "names": online, "internet": online, "phone": online}
            out["door"] = {**door, **home.get("door", {})} if lives else None
        return out

    def _desk(self) -> dict[str, Any]:
        return self.world.desktop.setdefault(self.node_id, {"installed": False, "running": False, "password": "", "viewers": 0})

    def _op_desktop(self, args: dict[str, Any]) -> Any:
        """The remote desktop helper of an invented Spark: install state, a session that runs or not."""
        op = args.get("op", "status")
        with self.world.lock:
            d = self._desk()
            display = args.get("display", ":5")
            if op in ("clip_get", "clip_set"):
                if not d.get("running"):
                    return {"error": "The desktop is not running.", "code": "remote_failed", "hint": ""}
                if op == "clip_get":
                    return dict(d.get("clip") or {"kind": "", "targets": []})
                kind = "image" if args.get("kind") == "image" else "text"
                path = self._sftp._p(f".config/prometheus-desktop/d{int(display[1:])}/clip-in.{'png' if kind == 'image' else 'txt'}")
                if not path.exists():
                    return {"error": "Nothing was uploaded for the clipboard.", "code": "remote_failed", "hint": ""}
                data = path.read_bytes()
                path.unlink()
                if kind == "image":
                    import base64

                    d["clip"] = {"kind": "image", "png": base64.b64encode(data).decode("ascii"), "width": 1, "height": 1, "bytes": len(data),
                                 "targets": ["image/png"]}
                else:
                    d["clip"] = {"kind": "text", "text": data.decode("utf-8"), "targets": ["UTF8_STRING"]}
                return {"ok": True, "kind": kind, "pid": 999}
            if op == "start":
                if not d.get("installed"):
                    return {"error": "The remote desktop packages are not installed.", "code": "remote_failed", "hint": ""}
                if not d.get("password"):
                    return {"error": "The session password is not set.", "code": "remote_failed", "hint": ""}
                again = d["running"]
                d["running"] = True
                d["geometry"] = args.get("geometry")
                d["idle_min"] = args.get("idle_min")
                d["keymap"] = args.get("keymap")
                d["started"] = d.get("started") or time.time()
            elif op == "stop":
                d["running"] = False
                d["started"] = None
            out = {"display": display, "port": 5900 + int(display[1:]), "installed": bool(d["installed"]),
                   "missing": [] if d["installed"] else list(args.get("packages") or [])[:3], "running": bool(d["running"]),
                   "pid": 4321 if d["running"] else 0, "viewers": int(d.get("viewers", 0)) if d["running"] else 0,
                   "has_password": bool(d.get("password")), "watchdog": bool(d["running"] and args.get("idle_min")), "user": "demo",
                   "desktop_dir": "/home/demo/Desktop" if d["installed"] else ""}
            if d["running"]:
                out["uptime_s"] = int(time.time() - (d.get("started") or time.time()))
            if not d["installed"]:
                out["sudo_ok"] = d.get("sudo_ok", True)
            if op == "start":
                out.update(started=not again, already=again)
            if op == "stop":
                out["stopped"] = True
            return out

    def open_tunnel(self, host: str, port: int) -> "FakeChannel":
        """A channel to the invented VNC server: greets like one and answers whatever is written in capitals."""
        from .errors import SparkError

        self._check_on()
        with self.world.lock:
            d = self._desk()
            if not d["running"]:
                raise SparkError("unavailable", f"{self.node_id}: nothing answers on {host}:{port} (demo).")
            d["viewers"] = d.get("viewers", 0) + 1
        return FakeChannel(self.world, self.node_id)

    def _op_accesslog(self, args: dict[str, Any]) -> Any:
        """The access lines of the container of a running invented server."""
        from .clients import parse_stamp

        meta = self.world.recipes_meta()
        out = {"ok": False, "container": "", "via": "", "lines": [], "truncated": False, "now": time.time(), "ssh_client": self.world.pc_address}
        for cand in args.get("containers") or []:
            recipe = cand[len("demo-"):] if cand.startswith("demo-") else cand
            with self.world.lock:
                nodes = self.world.serving.get(recipe)
                up = self.world.served_since.get(recipe, self.world.started)
            if nodes is None or self.node_id not in nodes or recipe not in meta:
                continue
            since = parse_stamp(args.get("since") or "") or 0
            lines = fake_access_lines(meta[recipe]["port"], since, out["now"], up - self.world.backfill_s, int(args.get("max_lines") or 20000))
            return {**out, "ok": True, "container": cand, "via": "sudo", "lines": lines}
        return {**out, "error": "no_container"}

    def _op_workshop(self, args: dict[str, Any]) -> Any:
        """The workshop folder of an invented Spark: what runs in it is what the test or the demo put there."""
        op, w = args.get("op", "look"), self.world
        with w.lock:
            d = w.workshop.setdefault(self.node_id, {"state": {}, "uses": [], "notice": None, "bell": {"up": False}})
            busy = any(self.node_id in nodes for nodes in w.serving.values())
            free = (121 - (98 if busy else 8)) * 1024**3
            if op == "notice":
                d["notice"] = args.get("notice")
                return {"notice": d["notice"]}
            if op == "stop":
                names = set(args.get("names") or [])
                gone = [u for u in d["uses"] if not names or u["name"] in names]
                stuck = [u for u in gone if u.get("stuck")]
                d["uses"] = [u for u in d["uses"] if u not in gone or u in stuck]
                return {"stopped": sum(u["processes"] for u in gone if u not in stuck), "forced": 0, "names": sorted(u["name"] for u in gone), "available": free,
                        "left": [{"pid": 7, "name": u["name"], "command": u["name"]} for u in stuck]}
            if op == "free":
                return {"available": w.free_after.get(self.node_id, free) if hasattr(w, "free_after") else free, "cache": True, "top": [{"rss": 9 * 10**9, "pid": 7, "command": "demo"}]}
            if op == "bell_start":
                d["bell"] = {"up": True, "port": args["port"], "asked": 0, "last": None, "who": {}, "message": args.get("message")}
                return d["bell"]
            if op == "bell_stop":
                d["bell"] = {"up": False}
                return d["bell"]
            if op == "bell_message":
                d["bell"]["message"] = args.get("message")
                return d["bell"]
            if op == "guard_start":
                d["guard"] = {"up": True, "level": "ok", "cores": args["config"]["cores"], "of": 20, "gpu_c": 45.0, "board_c": 50.0, "gpu_busy": False, "cuts": 0, "last_cut": None, "paused": [], "code": args["config"].get("code")}
                return d["guard"]
            if op == "guard_stop":
                d["guard"] = {"up": False}
                return d["guard"]
            if op == "gpu_cap":
                if d.get("gpu_uncapped"):
                    return {"ok": False, "mhz": args.get("mhz"), "said": "a password is required"}
                d["gpu_mhz"] = args.get("mhz")
                return {"ok": True, "mhz": args.get("mhz")}
            if op == "outputs":
                base = self._sftp._p(f"{args['root'].replace('~', HOME, 1)}/jobs/{args['task']}")
                files = [{"name": p.name, "path": self._remote(str(p)), "size": p.stat().st_size} for p in sorted((base / "out").glob("*")) if p.is_file()]
                result = base / "result.json"
                return {"files": files, "result": json.loads(result.read_text(encoding="utf-8")) if result.exists() else None}
            return {"root": args["root"], "exists": bool(d["state"]), "state": d["state"], "uses": [dict(u) for u in d["uses"]], "copies": d.get("copies") or [],
                    "disk": {"total": 4 * 10**12, "free": 37 * 10**11}, "notice": d["notice"], "bell": d["bell"],
                    "guard": d.get("guard") or {"up": False}, "available": free, "time": time.time()}

    def _op_jobs(self, args: dict[str, Any]) -> Any:
        op = args.get("op", "status")
        w = self.world
        if op == "start":
            job = {"id": args["id"], "node": self.node_id, "cmd": args["cmd"], "watch": args.get("watch", ""), "start": time.time(),
                   "env": args.get("env") or {}, "state": "running", "rc": None}
            with w.lock:
                w.jobs[args["id"]] = job
            return self._status(job)
        if op == "kill":
            out = []
            for i in args.get("ids", []):
                job = w.jobs.get(i)
                if job and job["state"] == "running":
                    job.update(state="failed", rc=-15)
                out.append(self._status(job) if job else {"id": i, "state": "missing"})
            return {"jobs": out}
        out = []
        for i in args.get("ids") or [j for j, v in w.jobs.items() if v["node"] == self.node_id]:
            job = w.jobs.get(i)
            out.append(self._status(job) if job else {"id": i, "state": "missing"})
        return {"jobs": out}

    def _status(self, job: dict[str, Any]) -> dict[str, Any]:
        w = self.world
        elapsed = time.time() - job["start"]
        if job["state"] == "running" and elapsed >= w.job_s:
            self._finish(job)
        watched = None
        if job.get("watch"):
            local = Path(self._local(job["watch"].replace("~", HOME, 1)))
            watched = sum(p.stat().st_size for p in local.rglob("*") if p.is_file()) if local.exists() else 0
            if job["state"] == "running":
                watched = int(6144 * min(1.0, elapsed / w.job_s))
        if "provision.sh" in job["cmd"] or "run_task.sh" in job["cmd"]:
            share = min(1.0, elapsed / w.job_s)
            log = f'@@{{"progress": {share:.2f}, "es": "Paso {int(share * 4) + 1} (demo)", "en": "Step {int(share * 4) + 1} (demo)"}}\n'
            return {"id": job["id"], "pid": 1000, "rc": job["rc"], "state": "running" if job["state"] == "running" else ("done" if job["rc"] == 0 else "failed"),
                    "log": log, "watched_bytes": watched, "started": job["start"]}
        log = f"$ {job['cmd'][:200]}\n" + ("done\n" if job["state"] != "running" else f"{int(100 * min(1, elapsed / w.job_s))}%\n")
        return {"id": job["id"], "pid": 1000, "rc": job["rc"], "state": "running" if job["state"] == "running" else ("done" if job["rc"] == 0 else "failed"),
                "log": log, "watched_bytes": watched, "started": job["start"]}

    def _script_fails(self, cmd: str) -> bool:
        """A recipe script that says `exit N` (N != 0) fails in the demo too: read it from the copy in the node's folder."""
        import re as _re

        m = _re.search(r"cd (\S+) && bash (\S+)", cmd)
        if not m:
            return False
        path = Path(self._local(m.group(1).strip("'").replace("~", HOME, 1))) / m.group(2)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return False
        return bool(_re.search(r"^\s*exit\s+[1-9]", text, _re.M))

    def _finish(self, job: dict[str, Any]) -> None:
        job["state"] = "done"
        job["rc"] = 0
        cmd = job["cmd"]
        env = job.get("env", {})
        if "hf download" in cmd and job.get("watch"):
            d = Path(self._local(job["watch"].replace("~", HOME, 1)))
            d.mkdir(parents=True, exist_ok=True)
            (d / "config.json").write_text(json.dumps({"architectures": ["DemoForCausalLM"], "model_type": "demo", "max_position_embeddings": 131072}))
            (d / "model.safetensors").write_bytes(b"\0" * 6144)
        if "fail.sh" in cmd or "exit 3" in cmd or self._script_fails(cmd):
            job["state"], job["rc"] = "failed", 3
        if "apt-get install" in cmd:
            with self.world.lock:
                self._desk()["installed"] = True
        if "provision.sh" in cmd:
            with self.world.lock:
                self.world.workshop.setdefault(self.node_id, {"uses": [], "notice": None, "bell": {"up": False}})["state"] = {"version": env.get("TALLER_VERSION"), "tools": {"node": "v26"}}
        if "run_task.sh" in cmd:
            base = Path(self._local(cmd.split()[-1].strip("'").replace("~", HOME, 1)))
            order = json.loads((base / "task.json").read_text(encoding="utf-8"))
            (base / "out" / "resultado.txt").write_text(json.dumps(order["params"]), encoding="utf-8")
            (base / "result.json").write_text(json.dumps({"summary": {"es": "Hecho (demo)", "en": "Done (demo)"}, "main": "resultado.txt"}), encoding="utf-8")
        recipe = env.get("PROM_RECIPE")
        if recipe and "start.sh" in cmd:
            with self.world.lock:
                self.world.serving.setdefault(recipe, set()).add(self.node_id)
                self.world.served_since.setdefault(recipe, time.time())
        if recipe and "stop.sh" in cmd:
            with self.world.lock:
                nodes = self.world.serving.get(recipe, set())
                nodes.discard(self.node_id)
                if not nodes:
                    self.world.serving.pop(recipe, None)
                    self.world.served_since.pop(recipe, None)


class FakeChannel:
    """What ``open_tunnel`` returns in the demo: socket-like, greets with an RFB banner and echoes the bytes written upper-cased."""

    def __init__(self, world: FakeWorld, node_id: str):
        self.world = world
        self.node_id = node_id
        self.inbox: "queue.Queue[bytes]" = queue.Queue()
        self.inbox.put(b"RFB 003.008\n")
        self.timeout = 1.0
        self.closed = False

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def recv(self, n: int) -> bytes:
        import socket

        try:
            return self.inbox.get(timeout=self.timeout or 1.0) if not self.closed else b""
        except queue.Empty:
            if self.closed:
                return b""
            raise socket.timeout()

    def sendall(self, data: bytes) -> None:
        self.inbox.put(bytes(data).upper())

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            with self.world.lock:
                d = self.world.desktop.get(self.node_id)
                if d:
                    d["viewers"] = max(0, d.get("viewers", 0) - 1)
            self.inbox.put(b"")


def fake_factory(world: FakeWorld):
    def make(conf: dict[str, Any], settings: Any) -> FakeTransport:
        ids = [n["id"] for n in settings["nodes"]]
        return FakeTransport(conf["id"], world, ids.index(conf["id"]) if conf["id"] in ids else 0)

    return make


def demo_recipes(folder: Path) -> None:
    """Two example recipes for the demo, written once."""
    examples = {
        "glm53-tp3": {"title": "GLM-5.3-Flash NVFP4 · 3 Sparks (TP=3) · 1M", "nodes": ["spark1", "spark2", "spark3"], "head": "spark1", "port": 8000,
                      "served_model_name": "glm-5.3-flash", "model": "~/models/glm-5.3-flash-nvfp4", "max_model_len": 1048576, "engine": "vllm",
                      "memory_gb": 100, "ready_timeout_s": 60, "tags": ["1M", "TP=3"]},
        "qwen38-27b-1m": {"title": "Qwen3.8 27B NVFP4 · Spark3 · 1M", "nodes": ["spark3"], "port": 8001, "served_model_name": "qwen3.8-27b",
                          "model": "~/models/qwen3.8-27b-nvfp4", "max_model_len": 1048576, "engine": "vllm", "memory_gb": 60, "ready_timeout_s": 60,
                          "tags": ["1M"]},
    }
    for name, recipe in examples.items():
        d = folder / name
        if d.exists():
            continue
        d.mkdir(parents=True)
        (d / "recipe.json").write_text(json.dumps(recipe, indent=2), encoding="utf-8")
        (d / "start.sh").write_text("#!/bin/bash\necho start $PROM_NODE\n", encoding="utf-8")
        (d / "stop.sh").write_text("#!/bin/bash\necho stop $PROM_NODE\n", encoding="utf-8")
