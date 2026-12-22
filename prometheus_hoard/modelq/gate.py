"""The door of the model: the one address everybody uses, with the line behind it.

An OpenAI-compatible server of its own (``http://<this machine>:8887/v1``), in its own thread and with its own event loop, so nothing the page of
Prometheus does can make an answer wait. Every request for the model goes through ``Line`` (who goes in, who waits, who steps aside); what is not
an answer of the model (``/v1/models``, ``/health``...) passes straight through. ``/hoard/...`` is the door talking about itself: the queue, what
each app spends, how fast each one may go, and stopping one.

Requests that say the same at the same time share one answer, and one that is asked again later is answered from memory, unless it is said that
another one is wanted (``fresh``). While the model is away, whoever has somebody waiting is told at once and the rest wait here."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import socket
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional
from urllib.parse import parse_qs, urlsplit

import httpx

from . import words
from .answer import Answer, comment, plain_chat, replay, sse
from .classes import MACHINE, RANK, Ask, Turns, read, slug
from .ledger import Ledger
from .line import PACES, Call, Limits, Line
from .rates import Rates

log = logging.getLogger("prometheus.modelq")

GENERATES = re.compile(r"(^|/)(chat/completions|completions|responses|messages|generate|chat|invocations)/?$")
PASS_IN = ("authorization", "content-type", "accept", "anthropic-version", "anthropic-beta", "x-api-key", "openai-organization")
SAME_IGNORES = ("stream", "stream_options", "user", "rid", "request_id", "session_id", "priority", "extra_key", "metadata", "store", "cache_salt")
SPEAK_S = 0.4               # a stream that will wait longer than this is told so
HEARTBEAT_S = 8.0
AWAY_WAIT_S = {"due": 6 * 3600.0, "back": 3600.0, "night": 6 * 3600.0}
UNSAID_S = 120.0            # background that never said it could wait: its app may have another way of doing it, and is told
NOBODY_KNOWS_S = 300.0      # unloaded with no time to come back: waiting longer would only keep whoever asks hanging
MEMORY_BYTES = 48 * 2**20
MEMORY_S = {True: 7 * 86400.0, False: 6 * 3600.0}      # an answer without chance in it is always the same; one with it, for a while
AGAIN_S = 180.0             # asking for the same again right after having it is wanting another one
MAX_BODY = 128 * 2**20
ACCESS = ((b"access-control-allow-origin", b"*"),)


class Refused(Exception):
    def __init__(self, status: int, body: dict[str, Any], retry_after: Optional[float] = None):
        super().__init__(body.get("error", {}).get("message", ""))
        self.status, self.body, self.retry_after = status, body, retry_after


class Work:
    """A call with its answer and whoever is listening to it."""

    def __init__(self, call: Call, answer: Answer, ask: Ask, key: str):
        self.call, self.answer, self.key = call, answer, key
        self.asks: list[Ask] = [ask]
        self.leader = ask
        self.task: Optional[asyncio.Task[None]] = None
        self.why_ended = ""                     # cancelled | failed | done
        self.share_s = 0.0                      # machine time on its account
        self.away_since: Optional[float] = None
        self.tries = 0

    @property
    def ticket(self) -> str:
        return self.call.ticket


class Gate:
    def __init__(self, ledger: Ledger, *, state: Callable[[], dict[str, Any]], names: Callable[[], Mapping[str, str]] = dict, limits: Optional[Limits] = None,
                 emit: Optional[Callable[[str, dict[str, Any]], None]] = None, need: Optional[Callable[[str, str, bool], Any]] = None,
                 transport: Any = None, clock: Callable[[], float] = time.time, watch_s: float = 3.0):
        """``state()`` says what there is to talk to: ``{targets: [{key, base_url, models, engine, default}], why, back_at}`` (called off the loop)."""
        self.ledger, self._state, self._names, self._emit, self._need = ledger, state, names, emit, need
        self.clock = clock
        self.turns = Turns(clock)
        self.rates = Rates()
        self.line = Line(self.rates, limits, clock=clock, pace=ledger.pace)
        self.works: dict[str, Work] = {}
        self.same: dict[str, Work] = {}
        self.memory: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.memory_size = 0
        self.targets: list[dict[str, Any]] = []
        self.ready = False
        self.why = "starting"                   # "" | starting | unloaded | loading | down
        self.back_at: Optional[float] = None
        self.since = clock()
        self.watch_s = watch_s
        self._last_target: Optional[dict[str, Any]] = None
        self._asked: dict[str, float] = {}      # who has already been put down as needing the model
        self._told_away = False
        self._engine: dict[str, dict[str, Any]] = {}
        self.client = httpx.AsyncClient(transport=transport, trust_env=False, timeout=httpx.Timeout(connect=4.0, read=None, write=60.0, pool=None),
                                        limits=httpx.Limits(max_connections=200, max_keepalive_connections=40))
        self._stir = asyncio.Event()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closing = False
        self._loop_at = clock()

    # ------------------------------------------------------------------ life
    async def start(self) -> None:
        await self.look()
        self._spawn(self._tick())
        self._spawn(self._watch())

    async def close(self) -> None:
        self._closing = True
        for w in list(self.works.values()):
            self._finish(w, "cancelled")
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.client.aclose()

    def _spawn(self, work: Awaitable[Any]) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def stir(self) -> None:
        self._stir.set()

    # ------------------------------------------------------------------ is the model there
    async def look(self) -> None:
        """What there is to talk to now, as Prometheus sees it, and the server itself."""
        try:
            seen = await asyncio.to_thread(self._state)
        except Exception:  # noqa: BLE001 - keep what was known
            log.exception("state of the model")
            return
        targets = seen.get("targets") or []
        self._last_target = self._last_target or seen.get("usual")
        if targets:
            self.targets = targets
            self._last_target = targets[0]
            if not self.ready and await self._answers(targets[0]):
                self._came_back()
        elif self.ready or self.why == "starting" or self.why != (seen.get("why") or "unloaded") or self.back_at != seen.get("back_at"):
            self._went_away(seen.get("why") or "unloaded", seen.get("back_at"))
        if self.ready:
            await self._look_outside()

    async def _answers(self, target: dict[str, Any]) -> bool:
        try:
            r = await self.client.get(target["base_url"] + "/models", timeout=3.0)
            return r.status_code == 200 and bool((r.json() or {}).get("data"))
        except (httpx.HTTPError, ValueError):
            return False

    async def _look_outside(self) -> None:
        """How many the server is answering that did not come through here, and how many it takes at once."""
        target = self.targets[0]
        root = _root(target["base_url"])
        known = self._engine.setdefault(root, {})
        if target.get("engine") != "sglang" or known.get("mute"):
            return
        try:
            if "slots" not in known:
                r = await self.client.get(root + "/server_info", timeout=4.0)
                info = r.json() if r.status_code == 200 else {}
                known["slots"] = info.get("max_running_requests") if isinstance(info, dict) else None
                if isinstance(known["slots"], int) and known["slots"] > 0:
                    self.line.limits.slots = known["slots"]
            mine = len(self.line.running())
            r = await self.client.get(root + "/v1/loads", params={"include": "core"}, timeout=3.0)
            if r.status_code != 200:
                known["mute"] = True
                return
            rows = (r.json() or {}).get("loads") or []
            running = sum(int(x.get("num_running_reqs") or 0) + int(x.get("num_waiting_reqs") or 0) for x in rows if isinstance(x, dict))
            seen = max(0, running - max(mine, len(self.line.running())))
            self.line.outside = seen if seen <= known.get("outside", 0) or known.get("twice") else self.line.outside
            known["twice"], known["outside"] = seen > 0, seen       # one that is just ending is not counted: only what is still there next time
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass

    def _came_back(self) -> None:
        was = self.why
        self.ready, self.why, self.back_at, self.since = True, "", None, self.clock()
        self.rates.forget()
        if was == "starting":
            self.line.ready = True
        else:
            self.line.came_back()
            if self._told_away:
                self._say("back", {"waiting": len(self.line.waiting())})
        self._told_away = False
        self._asked.clear()
        self.stir()

    def _went_away(self, why: str, back_at: Optional[float]) -> None:
        if self.ready:
            self.since = self.clock()
        self.ready, self.why, self.back_at = False, why, back_at
        self.line.went_away()
        self._spawn(self._tell_away())
        for w in list(self.works.values()):
            if w.call.state == "running" and w.task is not None and not w.answer.first_token_at:
                w.task.cancel()                 # nothing said yet: back to the line, or told that it is away
            if not w.call.machine and w.call.state in ("waiting", "paused"):
                self._refuse_away(w)
        self.stir()

    async def _tell_away(self) -> None:
        """Once for each absence, when it is known why: a server that does not answer is often one that is being unloaded."""
        await asyncio.sleep(2.0 if self.why == "down" else 0.0)
        if not self.ready and not self._told_away:
            self._told_away = True
            self._say("away", {"why": self.why, "back_at": self.back_at})

    def _lost(self) -> None:
        """The server stopped answering: that is known now, and why, as soon as Prometheus says it."""
        self._went_away("down", None)
        self._spawn(self.look())

    def _say(self, kind: str, data: dict[str, Any]) -> None:
        if self._emit is not None:
            try:
                self._emit(kind, data)
            except Exception:  # noqa: BLE001
                log.debug("event %s", kind, exc_info=True)

    async def _watch(self) -> None:
        while not self._closing:
            try:
                await self.look()
            except Exception:  # noqa: BLE001 - the watch must survive anything
                log.exception("watch of the model")
            busy = bool(self.works)
            await asyncio.sleep(self.watch_s if busy or not self.ready else self.watch_s * 2)

    async def _tick(self) -> None:
        """Looks at the line whenever something changes, and a few times a second while there is somebody in it."""
        while not self._closing:
            try:
                await asyncio.wait_for(self._stir.wait(), 0.25 if self.works else 5.0)
            except asyncio.TimeoutError:
                pass
            self._stir.clear()
            try:
                self._charge()
                self._move()
            except Exception:  # noqa: BLE001
                log.exception("line of the model")

    def _charge(self) -> None:
        now = self.clock()
        gone, self._loop_at = max(0.0, now - self._loop_at), now
        running = [w for w in self.works.values() if w.call.state == "running"]
        for w in running:
            w.share_s += min(gone, now - (w.call.since or now)) / len(running)
            w.call.written = w.answer.written
            w.call.first_token = w.answer.first_token_at is not None

    def _move(self) -> None:
        go, stop = self.line.plan()
        for call in stop:
            w = self.works.get(call.ticket)
            if w is not None and w.task is not None and call.state == "running":
                w.task.cancel()
        for call in go:
            w = self.works.get(call.ticket)
            if w is not None and call.state in ("waiting", "paused"):
                self.line.started(call)
                w.away_since = None
                w.task = self._spawn(self._run(w))
        self.line.forecast()
        for w in self.works.values():
            if w.call.held == "off":
                self._refuse(w, 429, words.error("paused_by_person", words.both("Parado por ti en la cola del modelo", "Stopped by you in the model queue"), app=w.call.app, task=w.call.task))
                break

    # ------------------------------------------------------------------ in the server
    def _target(self, model: str) -> tuple[Optional[dict[str, Any]], str]:
        """The server for that model and the name it knows it by. The replicas of one model come in the order of least pressure."""
        name = (model or "").strip().lower()
        for t in self.targets:
            for m in t["models"]:
                if m.lower() == name:
                    return t, t.get("served") or m
        if name in ("", "auto", "default", "router") and self.targets:
            return self.targets[0], self.targets[0].get("served") or (self.targets[0]["models"] or [""])[0]
        return None, ""

    async def _run(self, w: Work) -> None:
        """One go at the answer: it ends it, or leaves it where it was for the next."""
        call, answer = w.call, w.answer
        target, model = self._target(w.leader.model)
        if target is None:
            known = ", ".join(sorted({m for t in self.targets for m in t["models"]})) or "—"
            text = words.both(f"Aquí no hay ningún modelo que se llame así. Hay: {known}", f"No model here has that name. There is: {known}")
            answer.refuse(404, json.dumps(words.error("model_not_found", text)).encode())
            return self._finish(w, "failed")
        answer.engine = target.get("engine") or ""
        answer.begin_part()
        rid = f"{call.ticket}-{answer.segments}"
        began = time.monotonic()
        got_headers = False
        try:
            if answer.plain:
                content = json.dumps(answer.payload(model, call.ticket), ensure_ascii=False).encode("utf-8", "surrogatepass")
            elif isinstance(answer.body, dict) and answer.body and w.leader.model != model:
                content = json.dumps({**answer.body, "model": model}, ensure_ascii=False).encode("utf-8", "surrogatepass")
            else:
                content = w.leader.raw
            url = target["base_url"] + _under(w.leader.path) if _under(w.leader.path) else _root(target["base_url"]) + w.leader.path
            async with self.client.stream("POST", url, content=content, headers=w.leader.headers) as r:
                got_headers = True
                self.router_note(target["key"], True)
                if r.status_code >= 400:
                    body = await r.aread()
                    if await self._try_again(w, r.status_code, began):
                        return
                    answer.refuse(r.status_code, body, r.headers.get("content-type", ""))
                    return self._finish(w, "failed")
                if answer.plain:
                    await self._read_chat(w, r)
                else:
                    await self._read_raw(w, r)
        except asyncio.CancelledError:
            if w.why_ended:                     # nobody wants it any more
                self._abort(target, rid)
                raise
            self._abort(target, rid)
            self._step_aside(w)
            return
        except (httpx.HTTPError, ValueError) as exc:
            if not w.why_ended:
                await self._broke(w, target, exc, got_headers)
            return
        except Exception as exc:  # noqa: BLE001 - one bad answer never stops the line
            log.exception("answer %s", call.ticket)
            if not w.why_ended:
                answer.refuse(502, json.dumps(words.error("queue_failed", words.both(f"Fallo de la cola: {exc}"[:200], f"The queue failed: {exc}"[:200]))).encode())
                self._finish(w, "failed")
            return
        self._learn(w, time.monotonic() - began)
        self._finish(w, "done")

    async def _try_again(self, w: Work, status: int, began: float) -> bool:
        """A server that says it is not there is the model away, not an answer; one that trips once gets a second go."""
        if status == 503:
            self._lost()
        if w.answer.written or status < 500:
            return False
        if status == 503 or w.tries < 1:
            w.tries += 1
            self._step_aside(w)
            return True
        return False

    async def _read_chat(self, w: Work, r: httpx.Response) -> None:
        answer = w.answer
        if "event-stream" not in r.headers.get("content-type", ""):
            data = json.loads(await r.aread())      # a server that does not stream: the whole answer at once
            for chunk in replay({"id": "", "created": int(time.time()), "model": "", **data}):
                answer.feed(chunk, self.clock())
            answer._count(data.get("usage") or {})
            return
        async for line in r.aiter_lines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw == "[DONE]":
                break
            if not raw:
                continue
            chunk = json.loads(raw)
            if chunk.get("error"):
                raise httpx.RemoteProtocolError(str(chunk["error"])[:300])
            answer.feed(chunk, self.clock())
            if answer.finish == "abort":
                answer.finish = None
                raise httpx.RemoteProtocolError("the server dropped it")
        if answer.finish is None:
            raise httpx.RemoteProtocolError("the answer ended without saying so")

    async def _read_raw(self, w: Work, r: httpx.Response) -> None:
        answer = w.answer
        answer.raw_type = r.headers.get("content-type", "application/json")
        tail = b""
        async for piece in r.aiter_raw():
            if not piece:
                continue
            answer.raw.append(piece)
            answer.raw_started = True
            if answer.first_token_at is None:
                answer.first_token_at = self.clock()
            tail = (tail + piece)[-16384:]
            answer.bell.ring()
        found = {}
        for key in ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens", "cached_tokens", "cache_read_input_tokens"):
            hits = re.findall(rb'"' + key.encode() + rb'"\s*:\s*(\d+)', tail)
            if hits:
                found[key] = int(hits[-1])
        answer._count({"prompt_tokens": found.get("prompt_tokens", found.get("input_tokens", 0)), "completion_tokens": found.get("completion_tokens", found.get("output_tokens", 0)),
                       "prompt_tokens_details": {"cached_tokens": found.get("cached_tokens", found.get("cache_read_input_tokens", 0))}})

    async def _broke(self, w: Work, target: dict[str, Any], exc: Exception, got_headers: bool) -> None:
        """The connection was lost. Without the model, whoever can wait waits with what it had; the rest are told."""
        self.router_note(target["key"], False, f"{type(exc).__name__}: {exc}")
        there = await self._answers(target)
        if not there and self.ready:
            self._lost()
        if w.why_ended:
            return
        w.tries += 1
        if w.answer.pausable() and (w.call.machine or there) and w.tries <= 5:
            return self._step_aside(w)
        if not there:
            return self._refuse_away(w)
        text = words.both(f"El modelo cortó la respuesta: {exc}"[:220], f"The model cut the answer: {exc}"[:220])
        w.answer.refuse(502, json.dumps(words.error("answer_cut", text)).encode())
        self._finish(w, "failed")

    def _step_aside(self, w: Work) -> None:
        w.task = None
        w.call.written = w.answer.written
        w.call.first_token = False
        w.call.est.cached = w.call.est.prompt           # the server keeps what it had read
        self.line.stepped_aside(w.call)
        if not self.ready and not w.call.machine:
            self._refuse_away(w)
        w.answer.bell.ring()
        self.stir()

    def _abort(self, target: dict[str, Any], rid: str) -> None:
        """Closing the connection is enough for most servers; this one is told by name as well, so it stops at once."""
        if target.get("engine") == "sglang" and not self._closing:
            async def tell() -> None:
                try:
                    await self.client.post(_root(target["base_url"]) + "/abort_request", json={"rid": rid}, timeout=4.0)
                except httpx.HTTPError:
                    pass
            self._spawn(tell())

    def router_note(self, key: str, ok: bool, error: str = "") -> None:
        """Hook for the replica router (``Services`` sets it)."""

    def _learn(self, w: Work, took: float) -> None:
        a, c = w.answer, w.call
        usage = a.usage_view()
        self.rates.note_out(c.app, c.task, max(1, a.written))
        if a.plain:
            self.rates.remember(a.body)
        if a.segments == 1 and a.first_token_at and c.since:
            first = max(0.0, a.first_token_at - c.since)
            fresh = max(0, usage["prompt_tokens"] - a.cached_tokens)
            chars = len(w.leader.raw)
            self.rates.learn(out=a.written, write_s=max(0.0, took - first), streams=c.streams, read=fresh, read_s=first, alone=c.streams < 1.5,
                             chars=chars, prompt=usage["prompt_tokens"])

    # ------------------------------------------------------------------ endings
    def _finish(self, w: Work, state: str) -> None:
        if w.why_ended:
            return
        self._charge()
        w.why_ended = state
        self.line.ended(w.call)
        self.works.pop(w.ticket, None)
        if self.same.get(w.key) is w:
            self.same.pop(w.key, None)
        for ask in w.asks:
            if ask.turn is not None:
                ask.turn.live = max(0, ask.turn.live - 1)
        a, c = w.answer, w.call
        usage = a.usage_view()
        now = self.clock()
        self.ledger.note({"ticket": c.ticket, "t": now, "app": c.app, "task": c.task, "cls": c.cls, "model": w.leader.model, "state": state, "prompt": usage["prompt_tokens"],
                          "cached": a.cached_tokens, "out": a.written, "seconds": round(w.share_s, 3), "waited": round(c.waited_s, 2),
                          "ttft": round(a.first_token_at - w.leader.asked, 3) if a.first_token_at else None, "pauses": c.pauses, "work": w.leader.work,
                          "client": w.leader.client, "why": w.leader.why})
        if state == "done" and a.plain and a.finish in ("stop", "tool_calls", "length") and w.key:
            self._keep(w)
        if w.task is not None and state == "cancelled":
            w.task.cancel()
        a.end()
        self.stir()

    def _refuse(self, w: Work, status: int, body: dict[str, Any], retry_after: Optional[float] = None) -> None:
        if w.why_ended:
            return
        if retry_after:
            body["error"]["retry_after"] = round(retry_after)
        w.answer.refuse(status, json.dumps(body, ensure_ascii=False).encode())
        self._finish(w, "failed")

    def _away_error(self, cls: str) -> tuple[dict[str, Any], float]:
        now = self.clock()
        wait = max(5.0, self.back_at - now) if self.back_at and self.back_at > now else {"loading": 20.0, "down": 20.0}.get(self.why, 120.0)
        # Spread out, so that whoever was told to come back does not come back all at once.
        after = wait + random.uniform(0.0, 3.0 if cls == "person" else 45.0) + (0.0 if cls == "person" else 5.0 * RANK.get(cls, 1))
        text = words.away_text("loading" if self.why == "loading" else "down" if self.why == "down" else "unloaded", self.back_at)
        return words.error("model_away", text, why=self.why, back_at=self.back_at, retry_after=round(after)), after

    def patience(self, ask: Ask, begun: bool = False) -> float:
        """How long something that can wait waits here for a model that is away. When it is known that it comes later than that, not at all.
        ``begun``: part of its answer is written, and that is worth waiting for."""
        said = bool(ask.need) or ask.cls != "back" or begun
        limit = AWAY_WAIT_S.get(ask.cls, 600.0) if said else UNSAID_S
        if self.why != "unloaded" and (said or self.back_at is None):
            return limit
        if self.back_at is None:
            return min(limit, NOBODY_KNOWS_S) if said else 0.0
        return limit if self.back_at - self.clock() <= limit else 0.0

    def _refuse_away(self, w: Work) -> None:
        body, after = self._away_error(w.call.cls)
        self._needed(w.leader)
        self._refuse(w, 503, body, after)

    def _needed(self, ask: Ask) -> None:
        """The workshop is told that somebody asked for the model, once in a while for each one."""
        now = self.clock()
        if self._need is None or now - self._asked.get(ask.app, 0.0) < 30.0:
            return
        self._asked[ask.app] = now
        self._spawn(asyncio.to_thread(self._need, ask.app, ask.task, ask.cls == "person"))

    def cancel(self, ticket: str, mine: bool = False) -> bool:
        """Stops an answer. ``mine``: said by the app that asked for it, so another one waiting for the same answer keeps it."""
        w = self.works.get(ticket) or next((x for x in self.works.values() if any(a.ticket == ticket for a in x.asks)), None)
        if w is None:
            return False
        ask = next((a for a in w.asks if a.ticket == ticket), None)
        if mine and ask is not None and len(w.asks) > 1:
            ask.stopped = True
            w.answer.bell.ring()
            return True
        w.answer.refuse(499, json.dumps(words.error("cancelled", words.both("Cancelado", "Cancelled"))).encode())
        self._finish(w, "cancelled")
        return True

    # ------------------------------------------------------------------ memory
    def _key(self, ask: Ask, plain: bool) -> str:
        """The same question has the same key, asked by whoever it is and as a stream or not."""
        if not plain or ask.fresh or ask.body.get("seed") is not None:
            return ""
        body = {k: v for k, v in ask.body.items() if k not in SAME_IGNORES}
        return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()

    def _keep(self, w: Work) -> None:
        whole = w.answer.whole()
        if whole["choices"][0]["finish_reason"] == "length":
            return
        size = len(json.dumps(whole, ensure_ascii=False))
        if size > MEMORY_BYTES // 8:
            return
        old = self.memory.pop(w.key, None)
        if old:
            self.memory_size -= old["size"]
        temperature = w.leader.body.get("temperature")
        now = self.clock()
        self.memory[w.key] = {"whole": whole, "size": size, "made": now, "until": now + MEMORY_S[temperature == 0], "sure": temperature == 0,
                              "given": {(a.app, a.task): now for a in w.asks}}
        self.memory_size += size
        while self.memory_size > MEMORY_BYTES and self.memory:
            _, gone = self.memory.popitem(last=False)
            self.memory_size -= gone["size"]

    def _recall(self, ask: Ask, key: str) -> Optional[dict[str, Any]]:
        row = self.memory.get(key) if key else None
        now = self.clock()
        if row is None or now > row["until"]:
            return None
        if not row["sure"]:
            # A person who asks again wants another answer, and so does a program that has just had this one and asks for it again.
            if ask.cls == "person" or now - row["given"].get((ask.app, ask.task), -1e9) < AGAIN_S:
                return None
        row["given"][(ask.app, ask.task)] = now
        self.memory.move_to_end(key)
        return row["whole"]

    # ------------------------------------------------------------------ at the door
    def join(self, ask: Ask) -> tuple[Optional[Work], Optional[dict[str, Any]]]:
        """The work this request is part of, new or shared, or the answer that was already known."""
        plain = plain_chat(ask.path, ask.body)
        key = self._key(ask, plain)
        known = self._recall(ask, key)
        if known is not None:
            self.ledger.note({"ticket": ask.ticket, "t": self.clock(), "app": ask.app, "task": ask.task, "cls": ask.cls, "model": ask.model, "state": "done", "shared": 1,
                              "work": ask.work, "client": ask.client})
            return None, known
        w = self.same.get(key) if key else None
        if w is not None and not w.why_ended:
            w.asks.append(ask)
            if RANK[ask.cls] < RANK[w.call.cls]:
                w.call.cls = ask.cls                    # it goes as fast as whoever is in the greatest hurry
            self.ledger.note({"ticket": ask.ticket, "t": self.clock(), "app": ask.app, "task": ask.task, "cls": ask.cls, "model": ask.model, "state": "done", "shared": 1,
                              "work": ask.work, "client": ask.client})
        else:
            if ask.ticket in self.works:
                ask.ticket = f"{ask.ticket[:50]}_{random.randrange(16**6):06x}"
            call = Call(ask.ticket, ask.app, ask.task, ask.cls, self.rates.estimate(ask.body, ask.app, ask.task, ask.cls), ask.asked, due=ask.due)
            w = Work(call, Answer(ask.body, plain=plain), ask, key)
            call.pausable = w.answer.pausable
            self.works[call.ticket] = w
            self.line.add(call)
            if key:
                self.same[key] = w
        if ask.turn is not None:
            ask.turn.live += 1
            ask.turn.calls += 1
        self.stir()
        return w, None

    def leave(self, w: Work, ask: Ask) -> None:
        """Whoever was listening has gone. With nobody left there is nothing to answer, and the server is told."""
        if w.why_ended:
            return
        if ask in w.asks:
            w.asks.remove(ask)
            if ask.turn is not None:
                ask.turn.live = max(0, ask.turn.live - 1)
        if not w.asks:
            w.asks = [ask] if ask.turn is None else []
            self._finish(w, "cancelled")
        else:
            w.call.cls = min((a.cls for a in w.asks), key=lambda c: RANK[c])
            self.stir()

    def state_of(self, w: Work) -> dict[str, Any]:
        c = w.call
        if not self.ready and c.state != "running":
            text = words.state_text("away", back_at=self.back_at, why=self.why)
            return {"state": "away", "ticket": c.ticket, "why": self.why, "back_at": self.back_at, **text}
        state = "waiting" if c.state == "ended" else c.state
        text = words.state_text(state, place=c.place, eta_s=c.eta_s)
        return {"state": state, "ticket": c.ticket, "place": c.place if state == "waiting" else 0, "eta_s": round(c.eta_s) if c.eta_s is not None else None, "class": c.cls, **text}

    # ------------------------------------------------------------------ what it says of itself
    def snapshot(self) -> dict[str, Any]:
        now = self.clock()
        self.line.forecast()
        rows: dict[str, list[dict[str, Any]]] = {"running": [], "waiting": [], "paused": []}
        for w in self.works.values():
            c = w.call
            if c.state not in rows:
                continue
            row = {"ticket": c.ticket, "app": c.app, "task": c.task, "class": c.cls, "work": w.leader.work or None, "title": w.leader.title, "since": w.leader.asked,
                   "eta_s": round(c.eta_s) if c.eta_s is not None else None, "tokens": w.answer.written, "prompt": c.est.prompt, "shared": len(w.asks) - 1,
                   "client": w.leader.client, "why": w.leader.why or None}
            if c.state == "running":
                spent = now - (w.answer.first_token_at or now)
                row.update(started=c.started, phase=w.answer.phase, tps=round((w.answer.written - w.answer._before) / spent, 1) if spent > 1 and w.answer.segments == 1 else None)
            else:
                row.update(place=c.place, held=c.held or None, **words.state_text("waiting" if c.state == "waiting" else "paused", place=c.place, eta_s=c.eta_s))
            rows[c.state].append(row)
        rows["running"].sort(key=lambda r: (RANK[r["class"]], r["since"]))
        rows["waiting"].sort(key=lambda r: r["place"])
        text = words.line_text(len(rows["running"]), len(rows["waiting"]), len(rows["paused"])) if self.ready else words.away_text(self.why, self.back_at)
        return {"ok": True, "state": "ready" if self.ready else "away", "why": self.why or None, "model": self.model() or None,
                "since": self.since, "back_at": self.back_at, "text": text, "person": self.line.person_now(), "around": self.line.person_around(), **rows,
                "outside": self.line.outside, "limits": {"slots": self.line.limits.slots, "background": self.line.limits.alone, "beside": self.line.limits.around,
                                                         "ramp": self.line.ramp}, "speed": {"tps_alone": round(self.rates.tps(1), 1), "read_tps": round(self.rates.read)}, "now": now}

    def model(self) -> str:
        """The name of the model there is, or of the one that would be there."""
        target = (self.targets or [self._last_target])[0] or {}
        return str((target.get("models") or [""])[0])

    async def queue(self) -> dict[str, Any]:
        out = self.snapshot()
        out["today"] = (await asyncio.to_thread(self.ledger.spend, 1))["total"]
        return out


def _root(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


def _under(path: str) -> str:
    """The route under ``/v1``, or empty for the ones that live at the root of the server."""
    return path[3:] if path.startswith("/v1/") else ""


def free_port(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False
