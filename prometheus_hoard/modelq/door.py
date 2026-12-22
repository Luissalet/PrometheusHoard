"""The HTTP side of the gate (ASGI, no framework: every step of an answer is ours, also noticing that whoever asked has gone)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, unquote

import httpx

from . import words
from .answer import comment, replay, sse
from .classes import MACHINE, Ask, read, slug
from .gate import GENERATES, HEARTBEAT_S, MAX_BODY, PASS_IN, SPEAK_S, Gate, Work, _root
from .line import PACES

log = logging.getLogger("prometheus.modelq")
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding", "te", "trailer", "upgrade", "server", "date"}
STREAM_HEADERS = {"cache-control": "no-cache", "x-accel-buffering": "no"}


class Gone(Exception):
    """Whoever asked has closed the connection."""


class Door:
    def __init__(self, gate: Gate):
        self.gate = gate

    async def __call__(self, scope: dict[str, Any], receive: Callable[[], Any], send: Callable[[dict[str, Any]], Any]) -> None:
        if scope["type"] != "http":
            return
        path = unquote(scope.get("path") or "/")
        method = scope["method"].upper()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        query = {k: v[0] for k, v in parse_qs((scope.get("query_string") or b"").decode("latin-1")).items()}
        try:
            raw = await self._body(receive)
            if path == "/hoard" or path.startswith("/hoard/"):
                await self._about(method, path[7:], query, raw, send)
            elif method == "POST" and GENERATES.search(path):
                await self._answer(path if path.startswith("/") else "/" + path, headers, raw, (scope.get("client") or ("", 0))[0], receive, send)
            else:
                await self._through(method, path, scope.get("query_string") or b"", headers, raw, send)
        except (Gone, OSError):
            return
        except Exception as exc:  # noqa: BLE001 - an answer of its own instead of a dropped connection
            log.exception("%s %s", method, path)
            try:
                await _json(send, 500, words.error("queue_failed", words.both(f"Fallo de la cola: {exc}"[:200], f"The queue failed: {exc}"[:200])))
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    async def _body(receive: Callable[[], Any]) -> bytes:
        parts, size = [], 0
        while True:
            m = await receive()
            if m["type"] == "http.disconnect":
                raise Gone
            parts.append(m.get("body") or b"")
            size += len(parts[-1])
            if size > MAX_BODY:
                raise ValueError("the request is larger than 128 MB")
            if not m.get("more_body"):
                return b"".join(parts)

    @staticmethod
    async def _until_gone(receive: Callable[[], Any]) -> None:
        while (await receive())["type"] != "http.disconnect":
            pass

    # ------------------------------------------------------------------ an answer of the model
    async def _answer(self, path: str, headers: dict[str, str], raw: bytes, client: str, receive: Any, send: Any) -> None:
        g = self.gate
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            return await _json(send, 400, words.error("invalid_json", words.both("El cuerpo tiene que ser JSON", "The body must be JSON")))
        if not isinstance(body, dict):
            body = {}
        spoke = "hoard" in body
        ask = read(headers, body, path=path, raw=raw, client=client, turns=g.turns, names=g._names(), clock=g.clock)
        if spoke:
            ask.raw = json.dumps(body, ensure_ascii=False).encode("utf-8", "surrogatepass")
        ask.headers = {**{k: headers[k] for k in PASS_IN if k in headers}, "content-type": "application/json"}
        if ask.cls != "person" and g.ledger.pace(ask.app, ask.task) == "off":
            g.ledger.note({"ticket": ask.ticket, "t": g.clock(), "app": ask.app, "task": ask.task, "cls": ask.cls, "state": "failed", "why": "off", "client": client})
            text = words.both("Parado por ti en la cola del modelo", "Stopped by you in the model queue")
            return await _json(send, 429, words.error("paused_by_person", text, app=ask.app, task=ask.task, retry_after=3600), {"retry-after": "3600"})
        if not g.ready and ask.cls not in MACHINE:
            why, after = g._away_error(ask.cls)
            g._needed(ask)
            return await _json(send, 503, why, {"retry-after": str(max(1, round(after)))})
        work, known = g.join(ask)
        if known is not None:
            return await self._from_memory(ask, known, send)
        assert work is not None
        gone = asyncio.ensure_future(self._until_gone(receive))
        try:
            await (self._stream(work, ask, send, gone) if ask.stream else self._whole(work, ask, send, gone))
        finally:
            gone.cancel()
            g.leave(work, ask)

    @staticmethod
    def _label(work: Optional[Work], ask: Ask, **more: str) -> dict[str, str]:
        out = {"x-hoard-ticket": ask.ticket, "x-hoard-class": ask.cls, **more}
        if work is not None:
            out["x-hoard-waited-ms"] = str(int(work.call.waited_s * 1000))
            if len(work.asks) > 1 and work.leader is not ask:
                out["x-hoard-shared"] = "joined"
        if ask.why:
            out["x-hoard-why"] = ask.why
        return out

    async def _from_memory(self, ask: Ask, known: dict[str, Any], send: Any) -> None:
        label = self._label(None, ask, **{"x-hoard-shared": "memory"})
        if not ask.stream:
            return await _json(send, 200, known, label)
        await _start(send, 200, {"content-type": "text/event-stream; charset=utf-8", **STREAM_HEADERS, **label})
        tail = [{"id": known["id"], "object": "chat.completion.chunk", "created": known["created"], "model": known["model"], "choices": [], "usage": known["usage"]}] if _wants_usage(ask) else []
        await _send(send, sse(replay(known) + tail) + b"data: [DONE]\n\n", False)

    async def _news(self, work: Work, gone: "asyncio.Future[None]", timeout: float, seen: int) -> None:
        """Until there is something new, or whoever asked goes away."""
        bell = asyncio.ensure_future(work.answer.bell.wait(timeout, seen))
        try:
            await asyncio.wait({bell, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not bell.done():
                bell.cancel()
        if gone.done():
            raise Gone

    def _tired(self, work: Work, ask: Ask) -> bool:
        """It has waited for the model as long as it was ready to."""
        g = self.gate
        if g.ready or work.call.state == "running":
            work.away_since = None
            return False
        work.away_since = work.away_since or g.clock()
        limit = ask.wait_s if ask.wait_s is not None else max(g.patience(a, work.answer.written > 0) for a in [ask, *work.asks])
        return g.clock() - work.away_since >= limit

    async def _whole(self, work: Work, ask: Ask, send: Any, gone: "asyncio.Future[None]") -> None:
        a = work.answer
        while not a.done and not ask.stopped:
            if self._tired(work, ask):
                self.gate._refuse_away(work)
                break
            await self._news(work, gone, 5.0, a.bell.rings)
        label = self._label(work, ask)
        if ask.stopped:
            return await _json(send, 499, words.error("cancelled", words.both("Cancelado", "Cancelled")), label)
        if a.error is not None:
            return await _bytes(send, a.status, a.error, {**label, "content-type": a.error_type, **_after(a.error)})
        if a.plain:
            return await _json(send, 200, a.whole(), label)
        await _bytes(send, 200, b"".join(a.raw), {**label, "content-type": a.raw_type})

    async def _stream(self, work: Work, ask: Ask, send: Any, gone: "asyncio.Future[None]") -> None:
        g, a = self.gate, work.answer
        began, told_at, told = time.monotonic(), 0.0, ""
        started, i = False, 0

        async def start(kind: str = "") -> None:
            nonlocal started
            if not started:
                started = True
                await _start(send, 200, {"content-type": kind or "text/event-stream; charset=utf-8", **STREAM_HEADERS, **self._label(work, ask)})

        while True:
            data, seen = b"", a.bell.rings
            if ask.stopped:
                error = words.error("cancelled", words.both("Cancelado", "Cancelled"))
                if not started:
                    return await _json(send, 499, error, self._label(work, ask))
                return await _send(send, b"data: " + json.dumps(error, ensure_ascii=False).encode() + b"\n\ndata: [DONE]\n\n", False)
            if a.plain:
                if len(a.chunks) > i:
                    data, i = sse(a.chunks[i:]), len(a.chunks)
            elif len(a.raw) > i:
                data, i = b"".join(a.raw[i:]), len(a.raw)
            if data:
                await start("" if a.plain else a.raw_type)
                await _send(send, data, True)
            if a.done:
                if a.error is not None:
                    if not started:
                        return await _bytes(send, a.status, a.error, {**self._label(work, ask), "content-type": a.error_type, **_after(a.error)})
                    return await _send(send, b"data: " + a.error.replace(b"\n", b" ") + b"\n\ndata: [DONE]\n\n", False)
                await start("" if a.plain else a.raw_type)
                if a.plain:
                    return await _send(send, (sse([a.last_chunk()]) if _wants_usage(ask) else b"") + b"data: [DONE]\n\n", False)
                return await _send(send, b"", False)
            now = time.monotonic()
            quiet = work.call.state != "running" or a.first_token_at is None
            if quiet and now - began > SPEAK_S:
                if self._tired(work, ask):
                    g._refuse_away(work)
                    continue
                state = g.state_of(work)
                line = f"{state['state']} {state['es']}"
                if (line != told and now - told_at >= 1.0) or now - told_at >= HEARTBEAT_S:
                    told, told_at = line, now
                    if a.plain or not a.raw_started:
                        await start()
                        await _send(send, comment(state), True)
            await self._news(work, gone, 0.5 if quiet else 10.0, seen)

    # ------------------------------------------------------------------ everything else the server knows how to say
    async def _through(self, method: str, path: str, query: bytes, headers: dict[str, str], raw: bytes, send: Any) -> None:
        g = self.gate
        if not g.ready or not g.targets:
            why, after = g._away_error("person")
            return await _json(send, 503, why, {"retry-after": str(max(1, round(after)))})
        target = g.targets[0]
        url = (target["base_url"] + path[3:]) if path == "/v1" or path.startswith("/v1/") else _root(target["base_url"]) + path
        try:
            r = await g.client.request(method, url + (("?" + query.decode("latin-1")) if query else ""), content=raw or None,
                                       headers={k: headers[k] for k in PASS_IN if k in headers}, timeout=httpx.Timeout(60.0, connect=4.0))
        except httpx.HTTPError as exc:
            return await _json(send, 502, words.error("model_unreachable", words.both(f"El modelo no responde: {exc}"[:200], f"The model does not answer: {exc}"[:200])))
        await _bytes(send, r.status_code, r.content, {k: v for k, v in r.headers.items() if k.lower() not in HOP})

    # ------------------------------------------------------------------ the queue itself
    async def _about(self, method: str, what: str, query: dict[str, str], raw: bytes, send: Any) -> None:
        g = self.gate
        what = what.strip("/")
        if method == "GET":
            if what in ("", "queue"):
                return await _json(send, 200, await g.queue())
            if what == "spend":
                return await _json(send, 200, await asyncio.to_thread(g.ledger.spend, _int(query.get("days"), 1, 1, 366), query.get("app") or ""))
            if what == "recent":
                return await _json(send, 200, {"ok": True, "calls": await asyncio.to_thread(g.ledger.recent, _int(query.get("limit"), 50, 1, 500), query.get("app") or "")})
            if what == "waits":
                return await _json(send, 200, {"ok": True, "classes": await asyncio.to_thread(g.ledger.waits, float(_int(query.get("hours"), 24, 1, 24 * 45)))})
            if what == "health":
                return await _json(send, 200, {"ok": True, "service": "model-queue", "ready": g.ready})
            if what == "turns":
                return await _json(send, 200, {"ok": True, "turns": g.turns.open_now()})
            if what == "place":
                ticket = query.get("ticket") or ""
                w = g.works.get(ticket) or next((x for x in g.works.values() if any(a.ticket == ticket for a in x.asks)), None)
                return await _json(send, 200 if w else 404, {"ok": True, **g.state_of(w)} if w else {"ok": False, "error": "unknown ticket"})
        elif method == "POST":
            try:
                args = json.loads(raw) if raw else {}
            except ValueError:
                args = None
            if not isinstance(args, dict):
                return await _json(send, 400, {"ok": False, "error": "the body must be a JSON object"})
            status, out = await self.do(what, args)
            return await _json(send, status, out)
        await _json(send, 404, {"ok": False, "error": f"unknown: {method} /hoard/{what}"})

    async def do(self, what: str, args: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        g = self.gate
        if what == "cancel":
            done = g.cancel(str(args.get("ticket") or ""), bool(args.get("mine")))
            return (200, {"ok": True, "cancelled": args.get("ticket")}) if done else (404, {"ok": False, "error": "unknown ticket"})
        if what == "pace":
            app, task, pace = slug(args.get("app")), slug(args.get("task")), str(args.get("pace") or "").strip().lower()
            if not app or pace not in PACES:
                return 400, {"ok": False, "error": f"app and pace ({', '.join(PACES)}) are required"}
            await asyncio.to_thread(g.ledger.set_pace, app, task, pace, str(args.get("by") or "")[:60])
            g._say("pace", {"app": app, "task": task, "pace": pace})
            g.stir()
            return 200, {"ok": True, "app": app, "task": task, "pace": pace}
        if what == "served":
            work = str(args.get("work") or "").strip()[:200]
            if not work:
                return 400, {"ok": False, "error": "work is required"}
            n = await asyncio.to_thread(g.ledger.served, work, _int(args.get("kept"), 0, 0, 10**6), _int(args.get("discarded"), 0, 0, 10**6))
            return 200, {"ok": True, "work": work, "accounts": n}
        if what == "turns":
            turn_id = str(args.get("id") or "")[:120]
            if turn_id and g.turns.touch(turn_id):
                return 200, {"ok": True, "id": turn_id}
            turn, why = g.turns.open(slug(args.get("app")) or "desconocida", slug(args.get("how"), 20) or "page", turn_id)
            return (200, {"ok": True, "id": turn.id}) if turn else (429, {"ok": False, "error": why})
        return 404, {"ok": False, "error": f"unknown: {what}"}


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(value)))
    except (TypeError, ValueError):
        return default


def _wants_usage(ask: Ask) -> bool:
    options = ask.body.get("stream_options")
    return bool(isinstance(options, dict) and options.get("include_usage"))


def _after(error: bytes) -> dict[str, str]:
    try:
        value = json.loads(error)["error"].get("retry_after")
        return {"retry-after": str(int(value))} if value else {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


async def _start(send: Any, status: int, headers: dict[str, str]) -> None:
    await send({"type": "http.response.start", "status": status, "headers": [(k.encode("latin-1"), str(v).encode("latin-1", "replace")) for k, v in headers.items()]})


async def _send(send: Any, body: bytes, more: bool) -> None:
    await send({"type": "http.response.body", "body": body, "more_body": more})


async def _bytes(send: Any, status: int, body: bytes, headers: dict[str, str]) -> None:
    await _start(send, status, {**headers, "content-length": str(len(body))})
    await _send(send, body, False)


async def _json(send: Any, status: int, data: Any, headers: Optional[dict[str, str]] = None) -> None:
    await _bytes(send, status, json.dumps(data, ensure_ascii=False).encode("utf-8", "surrogatepass"), {"content-type": "application/json; charset=utf-8", **(headers or {})})
