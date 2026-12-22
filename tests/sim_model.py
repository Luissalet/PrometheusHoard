"""A pretend model server with the manners and the times of the real one, for the tests of the queue and for ``scripts/queue_bench.py``.

It behaves as SGLang does serving DeepSeek V4.1 Flash on four Sparks: at most sixteen answers at once, each one slower the more there are; a prompt is
read in pieces and nobody writes meanwhile; what was read is remembered, also when the request is dropped halfway; a dropped connection or
``/abort_request`` frees the place; ``continue_final_message`` goes on from the words it is given. What it says is countable (``t0 t1 … </think>
w0 w1 …``), so a missing or repeated word is seen at once. ``speed`` runs the clock faster."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import threading
import time
from collections import deque
from typing import Any, Optional

import uvicorn

TPS = ((1, 67.0), (2, 47.0), (4, 32.0), (8, 23.5), (16, 17.0))
READ_TPS = 4800.0
PIECE = 4096


def stream_tps(n: float) -> float:
    if n <= 1:
        return TPS[0][1]
    for (a, ta), (b, tb) in zip(TPS, TPS[1:]):
        if n <= b:
            return ta + (tb - ta) * (n - a) / (b - a)
    return TPS[-1][1] * 16 / n


class Req:
    def __init__(self, body: dict[str, Any], think: int, write: int, prompt: str):
        self.body, self.prompt, self.rid = body, prompt, str(body.get("rid") or "")
        self.think, self.write = think, write
        self.sent = 0.0
        self.given = 0
        self.out: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue()
        self.dead = False
        self.tokens = max(1, len(prompt) // 4)
        self.cached = 0
        self.steps = self.company = 0


class SimModel:
    def __init__(self, *, speed: float = 1.0, slots: int = 16, engine: str = "sglang"):
        self.speed, self.slots, self.engine = speed, slots, engine
        self.waiting: deque[Req] = deque()
        self.running: list[Req] = []
        self.reading: Optional[Req] = None
        self.memory: deque[str] = deque(maxlen=300)
        self.requests: list[dict[str, Any]] = []
        self.aborted: list[str] = []
        self.peak = 0
        self.status = 200                   # anything else is answered as it is
        self.fail_next = 0
        self.away = False
        self.busy_s = 0.0
        self.written = 0
        self.beside: dict[str, float] = {}  # how many were being written with each one, on average
        self._wake = asyncio.Event()

    # ------------------------------------------------------------------ the engine
    async def engine_loop(self) -> None:
        while True:
            self.running = [r for r in self.running if not r.dead]
            while self.waiting and self.waiting[0].dead:
                self.waiting.popleft()
            t0 = time.monotonic()
            if self.waiting and len(self.running) < self.slots:
                await self._read(self.waiting.popleft())
            elif self.running:
                await self._step()
            else:
                self._wake.clear()
                await self._wake.wait()
                continue
            self.busy_s += time.monotonic() - t0

    async def _read(self, r: Req) -> None:
        self.reading = r
        best = max((len(os.path.commonprefix([m, r.prompt])) for m in self.memory), default=0)
        r.cached = min(r.tokens - 1, best // 4)
        done = r.cached
        while done < r.tokens and not r.dead:
            piece = min(PIECE, r.tokens - done)
            await asyncio.sleep(max(0.02, piece / READ_TPS) / self.speed)
            done += piece
            self.memory.append(r.prompt[: done * 4])
        self.reading = None
        if not r.dead:
            self.memory.append(r.prompt)
            self.running.append(r)
            self.peak = max(self.peak, len(self.running))

    async def _step(self) -> None:
        dt = 0.05
        await asyncio.sleep(dt / self.speed)
        tps = stream_tps(len(self.running))
        for r in list(self.running):
            r.sent += tps * dt
            r.steps, r.company = r.steps + 1, r.company + len(self.running)
            self.beside[r.rid] = r.company / r.steps
            n = min(int(r.sent), r.think + r.write)
            if n > r.given:
                a, r.given = r.given, n
                self.written += n - a
                r.out.put_nowait({"from": a, "to": n})
            if r.given >= r.think + r.write:
                r.out.put_nowait(None)
                self.running.remove(r)
                self.memory.append(r.prompt)

    # ------------------------------------------------------------------ the requests
    def _plan(self, body: dict[str, Any]) -> Req:
        messages = list(body.get("messages") or [])
        tail = ""
        if body.get("continue_final_message") and messages and messages[-1].get("role") == "assistant":
            tail = messages.pop()["content"]
        text = json.dumps([body.get("tools") or "", messages], ensure_ascii=False)
        ask = str(messages[-1].get("content") if messages else "")
        think, write = (int(m.group(1)) if (m := re.search(rf"{k}=(\d+)", ask)) else d for k, d in (("think", 40), ("write", 60)))
        if (body.get("chat_template_kwargs") or {}).get("thinking") is False:
            think = 0
        self.offset = 0
        limit = body.get("max_tokens") or body.get("max_completion_tokens")
        said_t = [int(x) for x in re.findall(r"t(\d+) ", tail)]
        said_w = [int(x) for x in re.findall(r"w(\d+) ", tail)]
        r = Req(body, think, write, text + tail)
        r.t0 = said_t[-1] + 1 if said_t else 0
        r.w0 = said_w[-1] + 1 if said_w else 0
        r.past_think = "</think>" in tail or think == 0
        r.think = 0 if r.past_think else max(0, think - r.t0)
        r.write = max(0, write - r.w0)
        r.blind = "</think>" in tail            # it has not seen the end of the reasoning: it was ours
        r.cut = False
        if isinstance(limit, int) and r.think + r.write > limit:
            r.write = max(0, limit - r.think)
            r.think = min(r.think, limit)
            r.cut = True
        return r

    def _pieces(self, r: Req, a: int, b: int) -> list[dict[str, Any]]:
        think = "".join(f"t{r.t0 + i} " for i in range(a, min(b, r.think)))
        write = "".join(f"w{r.w0 + i - r.think} " for i in range(max(a, r.think), b))
        out = []
        if think:
            out.append({"reasoning_content": think, "content": None})
        if write:
            out.append({"reasoning_content": write, "content": None} if r.blind else {"content": write, "reasoning_content": None})
        return out

    async def chat(self, body: dict[str, Any], send: Any, receive: Any) -> None:
        r = self._plan(body)
        self.requests.append(body)
        self.waiting.append(r)
        self._wake.set()

        async def gone() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass
            if not r.dead and r.given < r.think + r.write:
                self.aborted.append(r.rid)
            r.dead = True
            r.out.put_nowait(None)

        watch = asyncio.ensure_future(gone())
        rid = r.rid or f"chatcmpl-{id(r)}"
        base = {"id": rid, "object": "chat.completion.chunk", "created": int(time.time()), "model": body.get("model")}
        options = body.get("stream_options") or {}
        usage = lambda: {"prompt_tokens": r.tokens, "completion_tokens": r.given, "total_tokens": r.tokens + r.given, "prompt_tokens_details": {"cached_tokens": r.cached}}  # noqa: E731
        end = "length" if r.cut else "stop"
        try:
            if not body.get("stream"):
                while await r.out.get() is not None:
                    pass
                parts = self._pieces(r, 0, r.given)
                message = {"role": "assistant", "content": "".join(p.get("content") or "" for p in parts), "reasoning_content": "".join(p.get("reasoning_content") or "" for p in parts) or None}
                return await reply(send, 200, {**base, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": end}], "usage": usage()})
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})

            async def say(delta: dict[str, Any], finish: Optional[str] = None) -> None:
                chunk = {**base, "choices": [{"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish, "matched_stop": None}]}
                if options.get("continuous_usage_stats"):
                    chunk["usage"] = usage()
                await send({"type": "http.response.body", "body": f"data: {json.dumps(chunk)}\n\n".encode(), "more_body": True})

            await say({"role": "assistant", "content": ""})
            while (piece := await r.out.get()) is not None:
                for delta in self._pieces(r, piece["from"], piece["to"]):
                    await say(delta)
            if r.dead:
                return
            await say({}, end)
            if options.get("include_usage"):
                await send({"type": "http.response.body", "body": f"data: {json.dumps({**base, 'choices': [], 'usage': usage()})}\n\n".encode(), "more_body": True})
            await send({"type": "http.response.body", "body": b"data: [DONE]\n\n", "more_body": False})
        finally:
            watch.cancel()
            r.dead = True

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        raw = b""
        while True:
            m = await receive()
            if m["type"] == "http.disconnect":
                return
            raw += m.get("body") or b""
            if not m.get("more_body"):
                break
        path = scope["path"]
        if self.away:
            return await reply(send, 503, {"error": {"message": "unloaded", "code": "model_unloaded"}})
        if path == "/v1/models":
            return await reply(send, 200, {"object": "list", "data": [{"id": "deepseek-v4.1-flash", "object": "model", "max_model_len": 1048576}]})
        if path == "/server_info":
            return await reply(send, 200, {"max_running_requests": self.slots})
        if path == "/v1/loads":
            return await reply(send, 200, {"loads": [{"dp_rank": 0, "num_running_reqs": len(self.running) + bool(self.reading), "num_waiting_reqs": len(self.waiting)}]})
        if path == "/abort_request":
            rid = json.loads(raw)["rid"]
            for r in [*self.waiting, *self.running, *([self.reading] if self.reading else [])]:
                if r.rid == rid and not r.dead:
                    self.aborted.append(rid)
                    r.dead = True
                    r.out.put_nowait(None)
            return await reply(send, 200, {})
        if path == "/v1/chat/completions":
            if self.fail_next:
                self.fail_next -= 1
                return await reply(send, 500, {"error": {"message": "tripped"}})
            if self.status != 200:
                return await reply(send, self.status, {"error": {"message": "no", "code": self.status}})
            return await self.chat(json.loads(raw), send, receive)
        if path == "/v1/responses":
            return await reply(send, 200, {"id": "resp", "output": [], "usage": {"input_tokens": 11, "output_tokens": 7}})
        await reply(send, 404, {"error": {"message": path}})


async def reply(send: Any, status: int, data: Any) -> None:
    body = json.dumps(data).encode()
    await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


def free() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Served:
    """The pretend server on a real port, in a thread."""

    def __init__(self, sim: SimModel, port: int = 0):
        self.sim, self.port = sim, port or free()
        self.url = f"http://127.0.0.1:{self.port}/v1"
        self._server: Any = None
        self._thread: Optional[threading.Thread] = None

    def __enter__(self) -> "Served":
        async def main() -> None:
            self.sim._wake = asyncio.Event()
            engine = asyncio.ensure_future(self.sim.engine_loop())
            self._server = uvicorn.Server(uvicorn.Config(self.sim, host="127.0.0.1", port=self.port, log_level="error", access_log=False, lifespan="off", timeout_graceful_shutdown=1))
            await self._server.serve()
            engine.cancel()

        self._thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
        self._thread.start()
        while self._server is None or not self._server.started:
            time.sleep(0.01)
        return self

    def __exit__(self, *exc: Any) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)
