"""Who is asking and how much it can wait.

Five classes, from the one that goes in now to the one that waits for everybody. The caller says which (``X-Hoard-Class`` or ``need`` in the
``hoard`` object of the body) and, when it does not, it is worked out from what came with the request. ``person`` is not a word anyone can just
say: it needs a **turn**, opened by a real gesture, that lasts a quarter of an hour, serves three calls at once and cannot be opened more often
than a person acts. What does not hold is served as ``sight``, and the line says why."""

from __future__ import annotations

import re
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

CLASSES = ("person", "sight", "due", "back", "night")
RANK = {c: i for i, c in enumerate(CLASSES)}
MACHINE = ("due", "back", "night")
WORDS = {"person": "person", "persona": "person", "foreground": "person", "interactive": "person", "sight": "sight", "vista": "sight", "visible": "sight",
         "due": "due", "hora": "due", "back": "back", "background": "back", "fondo": "back", "batch": "back", "night": "night", "noche": "night"}

TURN_S = 15 * 60.0          # without another gesture, a turn is no longer somebody looking at the screen
TURN_CALLS = 3              # what one person waits for at once; a turn that fans out keeps going as ``sight``
TURNS_A_MINUTE = 6          # nobody opens more in one app
TURNS_A_MINUTE_ALL = 12
_NAME = re.compile(r"[^a-z0-9._/-]+")
_AGENTS = (("codex", "codex"), ("claude", "claude"), ("opencode", "opencode"), ("cursor", "cursor"), ("faustus", "faustus"), ("hoard", "hoard"))


def slug(value: Any, limit: int = 60) -> str:
    return _NAME.sub("-", str(value or "").strip().lower()).strip("-")[:limit]


@dataclass
class Turn:
    id: str
    app: str
    how: str
    opened: float
    seen: float
    live: int = 0
    calls: int = 0


class Turns:
    """The turns a person has open. A turn is known the first time somebody names it: its id says when it was opened."""

    def __init__(self, clock: Any = time.time):
        self.clock = clock
        self._turns: dict[str, Turn] = {}
        self._opened: dict[str, deque[float]] = {}

    def _too_many(self, app: str, now: float) -> bool:
        mine = self._opened.setdefault(app, deque(maxlen=64))
        everyone = sum(1 for d in self._opened.values() for t in d if now - t < 60)
        return sum(1 for t in mine if now - t < 60) >= TURNS_A_MINUTE or everyone >= TURNS_A_MINUTE_ALL

    def open(self, app: str, how: str = "page", turn_id: str = "", at: Optional[float] = None) -> tuple[Optional[Turn], str]:
        now = self.clock()
        self._sweep(now)
        opened = min(now, at if at is not None else now)
        if now - opened > TURN_S:
            return None, "expired"
        if self._too_many(app, now):
            return None, "too_many"
        turn = Turn(turn_id or f"{how}.{app}.{int(now)}.{secrets.token_hex(4)}", app, how, opened, now)
        self._turns[turn.id] = turn
        self._opened[app].append(now)
        return turn, ""

    def find(self, turn_id: str, app: str) -> tuple[Optional[Turn], str]:
        """The open turn with that id. An id nobody has used yet opens it, with the time written in it."""
        now = self.clock()
        turn = self._turns.get(turn_id)
        if turn is not None:
            return (turn, "") if now - turn.seen <= TURN_S else (None, "expired")
        parts = turn_id.split(".")
        if len(parts) != 4 or not parts[2].isdigit() or len(parts[3]) < 6:
            return None, "unknown"
        return self.open(slug(parts[1]) or app, slug(parts[0], 20) or "page", turn_id, float(parts[2]))

    def touch(self, turn_id: str) -> bool:
        """Another gesture in the same turn: the person is still there."""
        turn = self._turns.get(turn_id)
        if turn:
            turn.seen = self.clock()
        return turn is not None

    def _sweep(self, now: float) -> None:
        for key in [k for k, t in self._turns.items() if now - t.seen > TURN_S and not t.live]:
            del self._turns[key]

    def open_now(self) -> list[dict[str, Any]]:
        now = self.clock()
        return [{"id": t.id, "app": t.app, "how": t.how, "opened": t.opened, "live": t.live, "calls": t.calls} for t in self._turns.values() if now - t.seen <= TURN_S]


@dataclass
class Ask:
    """One request as it came in: who, what for, how urgent, and the body that goes to the server."""

    ticket: str
    app: str
    task: str
    need: str                               # what it said ("" when it said nothing)
    cls: str                                # what it is served as
    path: str
    body: dict[str, Any]
    raw: bytes = b""
    stream: bool = False
    model: str = ""
    turn: Optional[Turn] = None
    due: Optional[float] = None
    work: str = ""
    title: str = ""
    fresh: bool = False
    wait_s: Optional[float] = None
    client: str = ""
    why: str = ""                           # why it is not served as it said
    asked: float = 0.0
    stopped: bool = False                   # this one was cancelled; whoever asked for the same goes on
    headers: dict[str, str] = field(default_factory=dict)


def app_of(headers: Mapping[str, str], client: str, names: Mapping[str, str]) -> str:
    app = slug(headers.get("x-hoard-app"))
    if app:
        return app
    origin = slug(headers.get("x-hoard-origin"))
    if origin:
        return origin
    agent = str(headers.get("user-agent") or "").lower()
    for hint, name in _AGENTS:
        if hint in agent:
            return name
    return slug(names.get(client)) or (f"equipo-{client}" if client else "desconocida")


def _seconds(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def read(headers: Mapping[str, str], body: dict[str, Any], *, path: str, raw: bytes, client: str, turns: Turns, names: Mapping[str, str] = {},
         clock: Any = time.time) -> Ask:
    """The request, understood. The ``hoard`` object of the body says the same as the headers and never reaches the server."""
    said = body.pop("hoard", None) if isinstance(body, dict) else None
    said = said if isinstance(said, dict) else {}

    def pick(key: str, header: str) -> Any:
        return said.get(key) if said.get(key) not in (None, "") else headers.get(header)

    app = slug(said.get("app")) or app_of(headers, client, names)
    need = WORDS.get(str(pick("need", "x-hoard-class") or "").strip().lower(), "")
    turn_id = str(pick("turn", "x-hoard-turn") or "").strip()[:120]
    due = _seconds(pick("due", "x-hoard-due"))
    fresh = str(pick("fresh", "x-hoard-fresh") or "").strip().lower() in ("1", "true", "yes", "si", "sí")
    ticket = re.sub(r"[^A-Za-z0-9_-]", "", str(pick("ticket", "x-hoard-ticket") or ""))[:64] or "q_" + secrets.token_hex(8)
    turn, why = (turns.find(turn_id, app) if turn_id else (None, ""))
    cls = need
    if turn is not None and need in ("", "person"):
        cls = "person"
        if turn.live >= TURN_CALLS:
            cls, why = "sight", "busy_turn"
    elif need == "person":
        cls, why = "sight", why or "no_turn"
    elif not need:
        cls = "due" if due else "sight" if turn_id else "back"
    if cls == "due" and not due:
        cls = "back"
    return Ask(ticket=ticket, app=app, task=slug(pick("task", "x-hoard-for")) or guess_task(path, body), need=need, cls=cls, path=path, body=body, raw=raw,
               stream=bool(body.get("stream")) if isinstance(body, dict) else False, model=str(body.get("model") or "") if isinstance(body, dict) else "",
               turn=turn if cls == "person" else None, due=due, work=str(pick("work", "x-hoard-work") or "").strip()[:200],
               title=" ".join(str(said.get("title") or "").split())[:120], fresh=fresh, wait_s=_seconds(pick("wait", "x-hoard-wait")), client=client,
               why=why if cls != need or why else "", asked=clock())


def guess_task(path: str, body: Any) -> str:
    if isinstance(body, dict) and body.get("tools"):
        return "agent"
    if path.endswith(("responses", "messages")):
        return "agent"
    return "chat" if path.endswith("chat/completions") else slug(path.rsplit("/", 1)[-1]) or "otros"
