"""One answer of the model while it is being written, for everybody who asked for it.

The server is always asked for a stream, also when whoever asked wants the answer whole: only a stream can be stopped halfway and gone on
with later. What has been written is kept here, so an answer that was cut (because a person came in, because the model was unloaded) goes on
from the same word: the conversation is sent again with what was already said as the beginning of the reply (``continue_final_message``), and
the server, that still remembers the prompt, does not read it again."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Iterable, Optional

CONTINUES = ("sglang", "vllm")              # servers that go on with a half-written reply
GRAMMARS = ("response_format", "regex", "ebnf", "structural_tag", "guided_json", "guided_regex", "guided_choice", "guided_grammar")
ODD = ("logprobs", "top_logprobs", "best_of", "return_hidden_states", "return_token_ids", "return_routed_experts", "return_prompt_token_ids",
       "return_meta_info", "input_ids", "beam_width")


class Bell:
    """Wakes whoever is waiting for news. ``rings`` says how many there have been: whoever waits says up to which one it had seen, so one that
    comes just before the wait is not lost."""

    def __init__(self) -> None:
        self._waiting: set[asyncio.Future[None]] = set()
        self.rings = 0

    def ring(self) -> None:
        self.rings += 1
        for f in self._waiting:
            if not f.done():
                f.set_result(None)
        self._waiting.clear()

    async def wait(self, timeout: float, seen: int) -> bool:
        if self.rings != seen:
            return True
        f: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiting.add(f)
        try:
            await asyncio.wait_for(f, timeout)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            self._waiting.discard(f)


def plain_chat(path: str, body: Any) -> bool:
    """A chat whose answer can be put together from a stream: one choice and nothing that only comes at the end."""
    if not path.rstrip("/").endswith("chat/completions") or not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        return False
    n = body.get("n")
    return (n in (None, 1)) and not any(body.get(k) for k in ODD)


def has_grammar(body: dict[str, Any]) -> bool:
    fmt = body.get("response_format")
    return bool(isinstance(fmt, dict) and fmt.get("type") not in (None, "text")) or any(body.get(k) for k in GRAMMARS if k != "response_format")


class Answer:
    def __init__(self, body: dict[str, Any], *, plain: bool, engine: str = ""):
        self.body = body
        self.plain = plain
        self.engine = engine
        self.bell = Bell()
        self.chunks: list[dict[str, Any]] = []      # as they go out
        self.think: list[str] = []
        self.write: list[str] = []
        self.tools: dict[int, dict[str, Any]] = {}
        self.phase = "read"                         # read | think | write | tool
        self.finish: Optional[str] = None
        self.stop_reason: Any = None
        self.usage: dict[str, Any] = {}
        self.first: dict[str, Any] = {}             # id, created and model of the first chunk: the ones the whole answer keeps
        self.segments = 0
        self._before = 0                            # tokens written before this part
        self._part = 0                              # and in it
        self._chars = 0
        self._counted = False                       # the server counts the tokens as it writes
        self.role_sent = False
        self.first_token_at: Optional[float] = None
        self.status = 200
        self.error: Optional[bytes] = None          # what the server said when it did not want it
        self.error_type = "application/json"
        self.done = False
        # a relay of any other route
        self.raw: list[bytes] = []
        self.raw_type = ""
        self.raw_started = False

    # ------------------------------------------------------------------ what can be done with it
    @property
    def written(self) -> int:
        return self._before + self._part

    def pausable(self) -> bool:
        if self.done or not self.plain:
            return False
        if self.phase == "read":
            return True
        if self.engine not in CONTINUES:
            return False
        if self.phase == "think":
            return True
        return self.phase == "write" and not self.body.get("tools") and not has_grammar(self.body)

    def prefix(self) -> str:
        think, write = "".join(self.think), "".join(self.write)
        if self.phase == "think":
            return think
        return f"{think}</think>{write}" if think else write

    def payload(self, model: str, ticket: str) -> dict[str, Any]:
        """What is sent to the server now: the whole request, or the rest of it."""
        body = dict(self.body)
        if model:
            body["model"] = model
        body["stream"] = True
        options = dict(body.get("stream_options") or {}) if isinstance(body.get("stream_options"), dict) else {}
        options["include_usage"] = True
        if self.engine in CONTINUES:
            options["continuous_usage_stats"] = True
        body["stream_options"] = options
        if self.engine == "sglang":
            body["rid"] = f"{ticket}-{self.segments}"
        if self.phase in ("think", "write") and (self.think or self.write):
            body["messages"] = [*self.body["messages"], {"role": "assistant", "content": self.prefix()}]
            body["continue_final_message"] = True
            if self.engine == "vllm":
                body["add_generation_prompt"] = False
            for key in ("max_tokens", "max_completion_tokens"):
                if isinstance(body.get(key), int):
                    body[key] = max(1, body[key] - self.written)
        return body

    # ------------------------------------------------------------------ what comes in
    def begin_part(self) -> None:
        self.segments += 1
        self._before, self._part = self.written, 0

    def feed(self, chunk: dict[str, Any], now: float) -> None:
        """One piece of the stream, cleaned and passed on."""
        usage = chunk.get("usage")
        if isinstance(usage, dict):
            self._count(usage)
        choices = chunk.get("choices") or []
        choice = next((c for c in choices if isinstance(c, dict) and c.get("index", 0) == 0), None)
        if choice is None:
            return                                  # the last one, with the counts: it is written again at the end with the total
        later = self.segments > 1
        delta = dict(choice.get("delta") or {})
        if later and self.phase == "write" and self.think and not isinstance(delta.get("content"), str):
            # The server believes the reply is still being thought: it has not seen the end of the reasoning, which was ours.
            moved = delta.pop("reasoning_content", None) or delta.pop("reasoning", None)
            if isinstance(moved, str):
                delta["content"] = moved
        think = delta.get("reasoning_content") or delta.get("reasoning")
        write = delta.get("content")
        calls = delta.get("tool_calls") or []
        if isinstance(think, str) and think:
            self.think.append(think)
            self._chars += len(think)
            self.phase = "think" if self.phase == "read" else self.phase
        if isinstance(write, str) and write:
            self.write.append(write)
            self._chars += len(write)
            self.phase = "write" if self.phase != "tool" else self.phase
        for i, piece in enumerate(calls):
            if isinstance(piece, dict):
                self._tool(piece, i)
        if self.phase != "read" and self.first_token_at is None:
            self.first_token_at = now
        if not self._counted:
            self._part = max(0, int(self._chars / 3.6) - self._before)
        reason = choice.get("finish_reason")
        if reason:
            self.finish = reason if isinstance(reason, str) else str((reason or {}).get("type") or "stop")
            self.stop_reason = choice.get("matched_stop") if "matched_stop" in choice else choice.get("stop_reason")
        empty = not think and not write and not calls and not reason and not delta.get("refusal")
        if empty and (self.role_sent or later):
            return
        if not self.first:
            self.first = {k: chunk[k] for k in ("id", "created", "model") if k in chunk}
        if self.role_sent:
            delta.pop("role", None)
        elif not delta.get("role"):
            delta["role"] = "assistant"
        self.role_sent = True
        out = {**chunk, **self.first, "choices": [{**choice, "delta": delta}]}
        out.pop("usage", None)
        self.chunks.append(out)
        self.bell.ring()

    def _tool(self, piece: dict[str, Any], ordinal: int) -> None:
        self.phase = "tool"
        row = self.tools.setdefault(piece.get("index", ordinal), {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
        if piece.get("id"):
            row["id"] = piece["id"]
        if piece.get("type"):
            row["type"] = piece["type"]
        f = piece.get("function") or {}
        if isinstance(f.get("name"), str):
            row["function"]["name"] += f["name"]
        if isinstance(f.get("arguments"), str):
            row["function"]["arguments"] += f["arguments"]
            self._chars += len(f["arguments"])

    def _count(self, usage: dict[str, Any]) -> None:
        if isinstance(usage.get("completion_tokens"), int):
            self._part, self._counted = usage["completion_tokens"], True
        if self.segments <= 1 or not self.usage:
            self.usage = {k: v for k, v in usage.items() if k != "completion_tokens"}

    # ------------------------------------------------------------------ how it ends
    def refuse(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.status, self.error, self.error_type, self.done = status, body, kind or "application/json", True
        self.bell.ring()

    def end(self) -> None:
        self.done = True
        self.bell.ring()

    def usage_view(self) -> dict[str, Any]:
        prompt = self.usage.get("prompt_tokens") if isinstance(self.usage.get("prompt_tokens"), int) else 0
        return {**self.usage, "prompt_tokens": prompt, "completion_tokens": self.written, "total_tokens": prompt + self.written}

    @property
    def cached_tokens(self) -> int:
        details = self.usage.get("prompt_tokens_details")
        value = details.get("cached_tokens") if isinstance(details, dict) else self.usage.get("cached_tokens")
        return value if isinstance(value, int) else 0

    def last_chunk(self) -> dict[str, Any]:
        """The counts, as the server sends them at the end when they were asked for."""
        return {"id": self.first.get("id") or "", "object": "chat.completion.chunk", "created": self.first.get("created") or int(time.time()),
                "model": self.first.get("model") or str(self.body.get("model") or ""), "choices": [], "usage": self.usage_view()}

    def whole(self) -> dict[str, Any]:
        """The answer as one piece."""
        message: dict[str, Any] = {"role": "assistant", "content": "".join(self.write) or (None if self.tools else ""),
                                   "reasoning_content": "".join(self.think) or None, "tool_calls": [self.tools[i] for i in sorted(self.tools)] or None}
        choice: dict[str, Any] = {"index": 0, "message": message, "logprobs": None, "finish_reason": self.finish or "stop"}
        if self.stop_reason is not None:
            choice["matched_stop"] = self.stop_reason
        return {"id": self.first.get("id") or "", "object": "chat.completion", "created": self.first.get("created") or int(time.time()),
                "model": self.first.get("model") or str(self.body.get("model") or ""), "choices": [choice], "usage": self.usage_view()}


def replay(whole: dict[str, Any]) -> list[dict[str, Any]]:
    """A remembered answer as the chunks of a stream."""
    base = {"id": whole["id"], "object": "chat.completion.chunk", "created": whole["created"], "model": whole["model"]}
    message = whole["choices"][0]["message"]
    out = []

    def piece(delta: dict[str, Any], finish: Optional[str] = None) -> None:
        out.append({**base, "choices": [{"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish}]})

    piece({"role": "assistant", "content": ""})
    if message.get("reasoning_content"):
        piece({"reasoning_content": message["reasoning_content"]})
    if message.get("content"):
        piece({"content": message["content"]})
    if message.get("tool_calls"):
        piece({"tool_calls": [{"index": i, **t} for i, t in enumerate(message["tool_calls"])]})
    piece({}, whole["choices"][0]["finish_reason"])
    return out


def sse(items: Iterable[dict[str, Any]]) -> bytes:
    return b"".join(b"data: " + json.dumps(i, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass") + b"\n\n" for i in items)


def comment(data: dict[str, Any]) -> bytes:
    """A line of the stream every client skips and ours read."""
    return b": hoard " + json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n\n"
