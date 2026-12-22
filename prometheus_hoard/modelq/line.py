"""The line in front of the model: who goes in, who waits and who steps aside.

One server answers several at once and each one more makes the others slower, so the question is never only "is there room". The rules:

* A person goes in now. What is in the background steps aside: what is still being read is cut and read again later (the server keeps what
  it had read), what is being thought or written is paused and goes on from the same word (``relay.py``).
* What a page needs to be drawn goes in beside the person, a few at a time. Work with a time goes before the rest and is treated as something
  a page needs when its time gets close.
* Background work fills the machine only while nobody is there: a handful at once if somebody has been around in the last minutes, most of
  the server when nobody has. It never goes in between two steps of a person's turn.
* Something that has waited for long behind a person who does not stop gets one place at a time: it goes slowly, but it goes.
* When the model comes back after being away, the line lets them in one by one, faster as they go well, instead of all at once.

Everything here is decided from the outside, with the clock and the numbers it is given: no input or output, so it can be tested whole."""

from __future__ import annotations

import heapq
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from .classes import MACHINE, RANK
from .rates import Estimate, Rates

QUIET_S = 3.0               # between two steps of a turn nobody else goes in
AROUND_S = 300.0            # somebody has been here lately
PATIENCE_S = 600.0          # waiting longer than this behind a person earns one place
GUARD_S = 60.0              # what earned it is not paused before this
NEARLY_S = 4.0              # what is about to finish finishes
BIG_READ = 20000            # tokens to read from which two at once would stop everybody else
RAMP_S = 2.0
PACES = ("normal", "slow", "night", "off")


@dataclass
class Limits:
    slots: int = 16             # what the server takes at once
    person: int = 12            # calls of people at once
    sight: int = 6              # pages, with nobody waiting
    sight_busy: int = 3         # pages, beside a person
    around: int = 3             # background, with somebody around
    alone: int = 12             # background, with nobody
    night_from: int = 23        # hours in which "only at night" work may run
    night_to: int = 8


@dataclass(eq=False)
class Call:
    """One answer the model has to give, for one or several that asked the same."""

    ticket: str
    app: str
    task: str
    cls: str
    est: Estimate
    created: float
    due: Optional[float] = None
    state: str = "waiting"              # waiting | running | paused | ended
    pausable: Callable[[], bool] = lambda: False
    started: Optional[float] = None     # the first time it went in
    since: Optional[float] = None       # this time
    waiting_since: float = 0.0
    ran_s: float = 0.0
    waited_s: float = 0.0
    written: int = 0
    first_token: bool = False
    pauses: int = 0
    guarded: bool = False
    streams: float = 1.0                # how many were at it with it, on average
    place: int = 0
    eta_s: Optional[float] = None
    held: str = ""                      # why it cannot go in whatever happens: "pace", "night"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def machine(self) -> bool:
        return self.cls in MACHINE

    @property
    def to_read(self) -> int:
        return max(0, self.est.prompt - self.est.cached)


class Line:
    def __init__(self, rates: Optional[Rates] = None, limits: Optional[Limits] = None, *, clock: Callable[[], float] = time.time,
                 pace: Callable[[str, str], str] = lambda app, task: "normal"):
        self.rates = rates or Rates()
        self.limits = limits or Limits()
        self.clock = clock
        self.pace = pace
        self.calls: list[Call] = []
        self.ready = True
        self.outside = 0                    # requests the server is answering that did not come through here
        self.person_left = 0.0              # when the last call of a person ended
        self.ramp: Optional[int] = None     # how many go in while the model has just come back
        self._ramp_at = 0.0
        self._last_slow: dict[tuple[str, str], tuple[float, float]] = {}

    # ------------------------------------------------------------------ in and out
    def add(self, call: Call) -> Call:
        call.waiting_since = self.clock()
        self.calls.append(call)
        return call

    def started(self, call: Call) -> None:
        now = self.clock()
        call.waited_s += max(0.0, now - call.waiting_since)
        call.state, call.since = "running", now
        call.started = call.started or now
        call.streams = max(1.0, float(len(self.running())))

    def stepped_aside(self, call: Call, *, paused: bool = True) -> None:
        now = self.clock()
        if call.state == "running":
            call.ran_s += max(0.0, now - (call.since or now))
        call.state = "paused" if paused and call.written else "waiting"
        call.pauses += 1 if paused else 0
        call.since, call.waiting_since, call.guarded = None, now, False

    def ended(self, call: Call) -> None:
        now = self.clock()
        if call.state == "running":
            call.ran_s += max(0.0, now - (call.since or now))
            if call.cls == "person":
                self.person_left = now
            if self.pace(call.app, call.task) == "slow":
                self._last_slow[(call.app, call.task)] = (now, call.ran_s)
        elif call.state in ("waiting", "paused"):
            call.waited_s += max(0.0, now - call.waiting_since)
        call.state = "ended"
        if call in self.calls:
            self.calls.remove(call)

    def came_back(self) -> None:
        self.ready, self.ramp, self._ramp_at = True, 1, self.clock()

    def went_away(self) -> None:
        self.ready = False

    # ------------------------------------------------------------------ looking at it
    def running(self) -> list[Call]:
        return [c for c in self.calls if c.state == "running"]

    def waiting(self) -> list[Call]:
        return [c for c in self.calls if c.state in ("waiting", "paused")]

    def person_now(self) -> bool:
        """Somebody is being answered, is about to be, or has just been and their turn may go on."""
        return any(c.cls == "person" for c in self.calls) or self.clock() - self.person_left < QUIET_S

    def person_around(self) -> bool:
        return self.person_now() or self.clock() - self.person_left < AROUND_S

    def is_night(self, at: Optional[float] = None) -> bool:
        hour = time.localtime(at if at is not None else self.clock()).tm_hour
        a, b = self.limits.night_from, self.limits.night_to
        return (hour >= a or hour < b) if a > b else a <= hour < b

    def _class(self, call: Call, now: float) -> str:
        """Work with a time is treated as something on screen when there is just enough time left to do it."""
        if call.cls == "due" and call.due:
            left = self.rates.seconds(call.est, max(2, len(self.running())), written=call.written)
            if now + left * 2 + 30 >= call.due:
                return "sight"
        return call.cls

    def _held(self, call: Call, now: float, going: Iterable[Call] = ()) -> str:
        """Why it does not go in even with the machine free. ``going`` are the ones already let in by this same decision."""
        if call.cls == "person":
            return ""
        pace = self.pace(call.app, call.task)
        if pace == "off":
            return "off"
        if pace == "night" and not (self.is_night(now) and not self.person_around()):
            return "night"
        if pace == "slow":
            if any(c is not call and c.app == call.app and c.task == call.task for c in (*self.running(), *going)):
                return "slow"
            ended, took = self._last_slow.get((call.app, call.task), (0.0, 0.0))
            if now - ended < min(300.0, took) or any(c is not call and self.pace(c.app, c.task) == "normal" and c.machine for c in self.waiting()):
                return "slow"
        return ""

    def _order(self, waiting: Iterable[Call], now: float) -> list[Call]:
        """Who is next: by class, then what was already begun, then whoever has fewer inside, then the oldest."""
        inside: dict[str, int] = {}
        for c in self.running():
            inside[c.app] = inside.get(c.app, 0) + 1
        rows = []
        for c in waiting:
            cls = self._class(c, now)
            rows.append(((RANK[cls], c.due or 0.0) if cls == "due" else (RANK[cls], 0.0), c.state != "paused", c))
        rows.sort(key=lambda r: (r[0], r[1], r[2].created))
        out: list[Call] = []
        groups: dict[Any, list[Call]] = {}
        for key, fresh, c in rows:
            groups.setdefault((key[0], fresh), []).append(c)
        for (rank, _), group in sorted(groups.items(), key=lambda g: g[0]):
            if rank in (RANK["person"], RANK["due"]):
                out.extend(group)
                continue
            seen = dict(inside)
            left = list(group)
            while left:                                 # turns between apps: one that asks for forty does not close the door to the rest
                pick = min(left, key=lambda c: (seen.get(c.app, 0), c.created))
                left.remove(pick)
                seen[pick.app] = seen.get(pick.app, 0) + 1
                out.append(pick)
        return out

    # ------------------------------------------------------------------ deciding
    def _machine_room(self, now: float) -> int:
        """How many of the background may be inside now."""
        if self.person_now():
            waiting = [c for c in self.waiting() if c.machine and not self._held(c, now)]
            starved = any(now - c.waiting_since > PATIENCE_S for c in waiting)
            return 1 if starved or any(c.guarded for c in self.running()) else 0
        room = self.limits.around if self.person_around() else self.limits.alone
        if self.ramp is not None:
            room = min(room, self.ramp)
        return room

    def _grow(self, now: float) -> None:
        if self.ramp is not None and now - self._ramp_at >= RAMP_S:
            self.ramp, self._ramp_at = self.ramp + 1, now
            if self.ramp >= self.limits.alone:
                self.ramp = None

    def plan(self) -> tuple[list[Call], list[Call]]:
        """``(who goes in, who steps aside)`` now."""
        now = self.clock()
        if not self.ready:
            return [], []
        self._grow(now)
        running = self.running()
        for c in running:
            c.streams += 0.1 * (len(running) - c.streams)
        slots = max(1, self.limits.slots - self.outside)
        order = self._order(self.waiting(), now)
        go: list[Call] = []
        stop: list[Call] = []
        people = [c for c in order if c.cls == "person"]
        inside = len(running)
        for c in people[: max(0, self.limits.person - sum(1 for r in running if r.cls == "person"))]:
            go.append(c)
            inside += 1
        person = self.person_now()
        if person:
            for c in running:
                if c.machine and not c.guarded and c.pausable() and self._left(c, len(running)) > NEARLY_S:
                    stop.append(c)
                    inside -= 1
        while inside > slots:                          # a full server: whoever matters least makes room, whatever it is doing
            victims = [c for c in running if c not in stop and c.cls != "person" and c.pausable()]
            if not victims:
                break
            victim = max(victims, key=lambda c: (RANK[c.cls], c.since or 0))
            stop.append(victim)
            inside -= 1

        room = (self.limits.sight_busy if person else self.limits.sight) - sum(1 for c in running if self._class(c, now) == "sight")
        for c in order:
            if self._class(c, now) != "sight" or c in go:
                continue
            if room <= 0 or inside >= slots:
                break
            c.held = self._held(c, now, go)
            if c.held:
                continue
            go.append(c)
            room -= 1
            inside += 1

        machine = [c for c in running if c.machine and self._class(c, now) != "sight" and c not in stop]
        room = self._machine_room(now) - len(machine)
        reading = any(c.machine and not c.first_token and c.to_read > BIG_READ for c in machine)
        for c in order:
            if not c.machine or self._class(c, now) == "sight" or c in go:
                continue
            c.held = self._held(c, now, go)
            if c.held:
                continue
            if c.to_read > BIG_READ and not c.written and reading:
                continue
            if room <= 0:
                # Night work leaves its place to what was asked by day.
                lower = [r for r in machine if RANK[r.cls] > RANK[c.cls] and r.pausable() and not r.guarded and self._left(r, len(running)) > NEARLY_S]
                if self._machine_room(now) > 0 and lower and c.cls != "night":
                    victim = max(lower, key=lambda r: (RANK[r.cls], r.since or 0))
                    stop.append(victim)
                    machine.remove(victim)
                    inside -= 1
                else:
                    continue
            else:
                room -= 1
            if inside >= slots:
                break
            c.guarded = person
            go.append(c)
            inside += 1
            reading = reading or c.to_read > BIG_READ
        for c in running:
            if c.guarded and now - (c.since or now) > GUARD_S and person:
                c.guarded = False
        return go, stop

    # ------------------------------------------------------------------ what each one is told
    def _left(self, call: Call, streams: int) -> float:
        return self.rates.seconds(call.est, max(1, streams), written=call.written)

    def forecast(self) -> None:
        """Place and time of everybody, playing the line forward with the times the model takes."""
        now = self.clock()
        running = self.running()
        streams = max(1, len(running))
        for c in running:
            c.place, c.eta_s = 0, max(1.0, self._left(c, streams))
        waiting = self._order([c for c in self.waiting()], now)
        person_s = max((c.eta_s or 0.0 for c in running if c.cls == "person"), default=0.0)
        delay = person_s + QUIET_S if self.person_now() else 0.0
        room = max(1, self.limits.around if self.person_around() else self.limits.alone)
        ends = [delay] * room
        for i, c in enumerate(sorted((c for c in running if c.machine), key=lambda c: c.eta_s or 0.0)[:room]):
            ends[i] = max(delay, c.eta_s or 0.0)
        heapq.heapify(ends)
        place = 0
        for c in waiting:
            c.held = self._held(c, now) if c.cls != "person" else ""
            cls = self._class(c, now)
            place += 1
            c.place = place
            if c.held in ("off", "night"):
                c.eta_s = None
                continue
            if cls in ("person", "sight"):
                c.eta_s = 1.0 if cls == "person" else max(1.0, min((r.eta_s or 1.0 for r in running if self._class(r, now) == "sight"), default=1.0))
                continue
            begin = heapq.heappop(ends)
            c.eta_s = max(1.0, begin)
            heapq.heappush(ends, begin + self.rates.seconds(c.est, max(streams, min(room, len(waiting))), written=c.written))
