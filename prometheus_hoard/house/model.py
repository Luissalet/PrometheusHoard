"""Does the model really answer? One short question with an answer that can be checked, different every time so no cache can give it.

A port that is open, a list of models and even a stream of tokens are not an answer. Each question ends as one of:

* ``ok``       the right number came back;
* ``wrong``    it spoke normally and got it wrong (on its own that is not a fault of the server);
* ``garbage``  the same token over and over, loose symbols, nothing readable;
* ``silent``   not one token in time: either it is busy with others or it hangs, and the server's own counters say which;
* ``refused``  nobody listens, or it answers an error.

``Doctor.look`` asks again before believing something bad: what counts is three questions in a row, not one."""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any, Callable, Optional

from ..serving import aggregate, metrics_url, parse_metrics

FIRST_TOKEN_S = 90.0
WHOLE_S = 180.0
TOKENS = 512            # room for a short thought; the answer itself is one number


def question(rng: Any = random) -> tuple[str, str]:
    a, b = rng.randint(12, 89), rng.randint(12, 89)
    return f"¿Cuánto es {a} más {b}? Contesta solo con el número.", str(a + b)


def readable(text: str) -> bool:
    """False for what a broken model writes: one token for ever, or symbols and replacement characters where there should be words."""
    words = text.split()
    if len(words) >= 24 and len(set(words)) <= max(3, len(words) // 20):
        return False
    tight = re.sub(r"\s+", "", text)
    if len(tight) >= 40 and re.search(r"(.{1,8}?)\1{11,}", tight):
        return False
    odd = sum(1 for ch in tight if ch == "\ufffd" or not (ch.isalnum() or ch in ".,;:!?¿¡()[]{}«»\"'`*+-=/<>#%&$€_\\|~^°—–…×÷→"))
    return not tight or odd / len(tight) < 0.3


def judge(said: str, thought: str, expected: str) -> str:
    if not (said + thought).strip():
        return "garbage"
    if not readable(said) or not readable(thought):
        return "garbage"
    if re.search(rf"(?<!\d){expected}(?!\d)", said or thought):
        return "ok"
    return "wrong"


def ask(base_url: str, model: str, *, rng: Any = random, transport: Any = None, first_s: float = FIRST_TOKEN_S, whole_s: float = WHOLE_S,
        headers: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """One question, read as it comes: ``{kind, text, first_s, seconds, tokens, error}``."""
    import httpx

    text, expected = question(rng)
    t0 = time.monotonic()
    said, thought, first, count, finish = "", "", None, 0, ""
    out = lambda kind, **more: {"kind": kind, "text": (said or thought).strip()[:200], "first_s": first and round(first, 2),  # noqa: E731
                                "seconds": round(time.monotonic() - t0, 2), "tokens": count, "expected": expected, **more}
    try:
        with httpx.Client(timeout=httpx.Timeout(first_s, connect=5.0), transport=transport) as client:
            with client.stream("POST", base_url.rstrip("/") + "/chat/completions", headers=headers,
                               json={"model": model, "messages": [{"role": "user", "content": text}], "max_tokens": TOKENS, "temperature": 0, "stream": True,
                                     "chat_template_kwargs": {"thinking": False, "enable_thinking": False}}) as r:
                if r.status_code != 200:
                    r.read()
                    return out("refused", error=f"HTTP {r.status_code}: {r.text[:160]}")
                for line in r.iter_lines():
                    if time.monotonic() - t0 > whole_s:
                        break
                    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                        continue
                    try:
                        choice = (json.loads(line[5:]).get("choices") or [{}])[0]
                    except ValueError:
                        continue
                    delta = choice.get("delta") or {}
                    piece, idea = delta.get("content") or "", delta.get("reasoning_content") or delta.get("reasoning") or ""
                    finish = choice.get("finish_reason") or finish
                    if piece or idea:
                        first = first if first is not None else time.monotonic() - t0
                        said, thought, count = said + piece, thought + idea, count + 1
                        if count >= 64 and not (readable(said) and readable(thought)):
                            return out("garbage", error="it repeats itself")
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError) as exc:
        return out("refused" if first is None else "silent", error=f"{type(exc).__name__}: {exc}"[:200])
    except httpx.HTTPError as exc:
        return out("silent", error=f"{type(exc).__name__}: {exc}"[:200])
    if first is None:
        return out("silent", error="it closed without a token")
    kind = judge(said, thought, expected)
    if kind == "wrong" and not said and finish == "length":     # still thinking when the room ended: it reasons, so it works
        kind = "ok"
    return out(kind, **({} if kind == "ok" else {"error": {"garbage": "what it writes cannot be read", "wrong": "wrong number"}[kind]}))


class Doctor:
    def __init__(self, get: Callable[[str, float], tuple[int, str]], *, asker: Callable[..., dict[str, Any]] = ask, sleep: Callable[[float], None] = time.sleep):
        self.get = get                # serving.get: the server's /metrics
        self.asker = asker
        self.sleep = sleep

    def counters(self, base_url: str) -> Optional[dict[str, Any]]:
        code, text = self.get(metrics_url(base_url), 4.0)
        return aggregate(parse_metrics(text)) if code == 200 else None

    def working(self, base_url: str, wait_s: float = 20.0) -> bool:
        """Whether tokens are coming out for somebody, whoever that is."""
        a = self.counters(base_url)
        if not a:
            return False
        self.sleep(wait_s)
        b = self.counters(base_url)
        moved = lambda k: b.get(k) is not None and a.get(k) is not None and b[k] > a[k]  # noqa: E731
        return bool(b and (moved("gen") or moved("prompt")))

    def look(self, base_url: str, model: str, *, tries: int = 3) -> dict[str, Any]:
        """``{state: ok|busy|bad, kind, asks}``. Bad needs ``tries`` bad answers in a row; a single good one settles it."""
        asks: list[dict[str, Any]] = []
        for i in range(tries):
            if i:
                self.sleep(5.0 * i)
            got = self.asker(base_url, model)
            asks.append(got)
            if got["kind"] == "ok":
                return {"state": "ok", "kind": "ok", "asks": asks, "first_s": got.get("first_s"), "seconds": got.get("seconds")}
            if got["kind"] == "silent" and self.working(base_url):
                return {"state": "busy", "kind": "busy", "asks": asks}
        kinds = [a["kind"] for a in asks]
        kind = next((k for k in ("garbage", "silent", "refused", "wrong") if kinds.count(k) * 2 >= len(kinds)), kinds[-1])
        return {"state": "bad", "kind": kind, "asks": asks, "error": asks[-1].get("error") or ""}
