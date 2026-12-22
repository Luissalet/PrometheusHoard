"""How long the model takes, learnt from what it takes.

The table to start from was measured on DeepSeek V4.1 Flash over four Sparks (sampled answers with reasoning, tokens per second of each
stream with 1, 2, 4, 8 and 16 at once); every answer that ends corrects it. Reading a prompt is much faster than writing one, and what the
server still remembers of a prompt is not read again, so both are counted apart."""

from __future__ import annotations

import hashlib
import json
import statistics
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any, Optional

STREAM_TPS = ((1, 67.0), (2, 47.0), (4, 32.0), (8, 23.5), (16, 17.0))
READ_TPS = 4800.0
CHARS_PER_TOKEN = 3.6
IMAGE_TOKENS = 1100
USUAL_OUT = {"person": 700, "sight": 350, "due": 700, "back": 700, "night": 1200}


def table_tps(streams: float) -> float:
    points = STREAM_TPS
    if streams <= points[0][0]:
        return points[0][1]
    for (a, ta), (b, tb) in zip(points, points[1:]):
        if streams <= b:
            return ta + (tb - ta) * (streams - a) / (b - a)
    return points[-1][1] * points[-1][0] / streams


@dataclass
class Estimate:
    prompt: int                 # tokens of the prompt
    cached: int                 # of them, the ones the server should remember
    out: int                    # tokens it will write


def _text_size(value: Any) -> tuple[int, int]:
    """Characters and pictures of a message's content."""
    if isinstance(value, str):
        return len(value), 0
    chars = pictures = 0
    if isinstance(value, list):
        for part in value:
            if isinstance(part, dict):
                if part.get("type") in ("image_url", "image", "input_image"):
                    pictures += 1
                else:
                    chars += len(str(part.get("text") or part.get("content") or ""))
    elif isinstance(value, dict):
        chars += len(json.dumps(value, ensure_ascii=False))
    return chars, pictures


class Rates:
    def __init__(self) -> None:
        self.decode = 1.0                               # measured / table
        self.read = READ_TPS
        self.density = CHARS_PER_TOKEN
        self._outs: OrderedDict[tuple[str, str], deque[int]] = OrderedDict()
        self._prefixes: OrderedDict[str, int] = OrderedDict()        # digest of a prompt up to one message -> tokens up to there

    # ------------------------------------------------------------------ speed
    def tps(self, streams: float) -> float:
        return max(1.0, table_tps(max(1.0, streams)) * self.decode)

    def learn(self, *, out: int, write_s: float, streams: float, read: int = 0, read_s: float = 0.0, alone: bool = False, chars: int = 0, prompt: int = 0) -> None:
        if out >= 40 and write_s > 0.5:
            seen = (out / write_s) / table_tps(max(1.0, streams))
            self.decode += 0.15 * (min(3.0, max(0.2, seen)) - self.decode)
        if alone and read >= 4000 and read_s > 0.3:
            self.read += 0.2 * (min(40000.0, max(300.0, read / read_s)) - self.read)
        if chars > 2000 and prompt > 200:
            self.density += 0.1 * (min(8.0, max(1.5, chars / prompt)) - self.density)

    def usual_out(self, app: str, task: str, cls: str) -> int:
        seen = self._outs.get((app, task))
        return int(statistics.median(seen)) if seen else USUAL_OUT.get(cls, 700)

    def note_out(self, app: str, task: str, tokens: int) -> None:
        row = self._outs.setdefault((app, task), deque(maxlen=20))
        self._outs.move_to_end((app, task))
        row.append(tokens)
        while len(self._outs) > 500:
            self._outs.popitem(last=False)

    # ------------------------------------------------------------------ prompts the server remembers
    def _steps(self, body: dict[str, Any]) -> list[tuple[str, int]]:
        """The prompt cut at its messages: a digest of everything up to each one, with the tokens that make it up."""
        h = hashlib.blake2b(digest_size=12)
        tools = json.dumps(body.get("tools") or "", sort_keys=True, ensure_ascii=False)
        h.update(tools.encode("utf-8", "surrogatepass"))
        tokens = len(tools) / self.density
        out = []
        for m in body.get("messages") or []:
            if not isinstance(m, dict):
                continue
            text = json.dumps(m, sort_keys=True, ensure_ascii=False)
            h.update(text.encode("utf-8", "surrogatepass"))
            chars, pictures = _text_size(m.get("content"))
            extra = len(json.dumps(m["tool_calls"], ensure_ascii=False)) if m.get("tool_calls") else 0
            tokens += (chars + extra) / self.density + pictures * IMAGE_TOKENS + 4
            out.append((h.hexdigest(), int(tokens)))
        return out

    def estimate(self, body: dict[str, Any], app: str, task: str, cls: str) -> Estimate:
        steps = self._steps(body) if isinstance(body, dict) and isinstance(body.get("messages"), list) else []
        if not steps:
            chars = len(json.dumps(body, ensure_ascii=False)) if body else 0
            steps = [("", int(chars / self.density))]
        prompt = steps[-1][1]
        cached = 0
        for digest, tokens in reversed(steps):
            if digest and digest in self._prefixes:
                cached = min(prompt, tokens)
                break
        limit = body.get("max_completion_tokens") or body.get("max_tokens") if isinstance(body, dict) else None
        out = self.usual_out(app, task, cls)
        if isinstance(limit, int) and limit > 0:
            out = min(out, limit)
        return Estimate(prompt, cached, max(1, out))

    def remember(self, body: dict[str, Any]) -> None:
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return
        for digest, tokens in self._steps(body):
            self._prefixes[digest] = tokens
            self._prefixes.move_to_end(digest)
        while len(self._prefixes) > 20000:
            self._prefixes.popitem(last=False)

    def forget(self) -> None:
        """The server started again: it remembers nothing."""
        self._prefixes.clear()

    def seconds(self, est: Estimate, streams: float, *, written: int = 0) -> float:
        """What is left of one answer with that many at once."""
        read = 0.0 if written else max(0, est.prompt - est.cached) / self.read
        return read + max(0, est.out - written) / self.tps(streams)
