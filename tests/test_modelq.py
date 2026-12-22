"""The line in front of the model, against a pretend server with the times of the real one (``sim_model.py``)."""

import json
import re
import threading
import time

import httpx
import pytest

from prometheus_hoard.modelq import ModelQueue
from prometheus_hoard.modelq.classes import Turns
from prometheus_hoard.modelq.line import Call, Limits, Line
from prometheus_hoard.modelq.rates import Estimate, Rates
from sim_model import Served, SimModel, free

MODEL = "deepseek-v4.1-flash"


class House:
    """The door and the server behind it, and the ways a test talks to them."""

    def __init__(self, tmp_path, sim, server, **settings):
        self.sim, self.server = sim, server
        self.seen = {"why": "", "back_at": None, "there": True}
        self.events, self.needed = [], []
        conf = {"queue_enabled": True, "queue_port": free(), "queue_host": "127.0.0.1", "queue_public_url": "", "queue_limits": {}, **settings}
        self.q = ModelQueue(tmp_path / "modelq.sqlite3", self.state, conf, emit=lambda k, d: self.events.append((k, d)),
                            need=lambda app, task, person: self.needed.append((app, task, person)))

    def state(self):
        if not self.seen["there"]:
            return {"targets": [], "why": self.seen["why"], "back_at": self.seen["back_at"]}
        return {"targets": [{"key": "ds", "base_url": self.server.url, "models": [MODEL], "engine": "sglang"}], "why": "", "back_at": None}

    @property
    def url(self):
        return self.q.address() + "/chat/completions"

    def body(self, text, **more):
        return {"model": MODEL, "messages": [{"role": "user", "content": text}], **more}

    def head(self, app="writer", task="", need="", turn=False, **more):
        out = {"X-Hoard-App": app, **{f"X-Hoard-{k}": str(v) for k, v in more.items()}}
        if task:
            out["X-Hoard-For"] = task
        if need:
            out["X-Hoard-Class"] = need
        if turn:
            out["X-Hoard-Turn"] = turn if isinstance(turn, str) else f"page.{app}.{int(time.time())}.{time.monotonic_ns():x}"
        return out

    def ask(self, text, head=None, **more):
        return httpx.post(self.url, json=self.body(text, **more), headers=head or self.head(), timeout=60)

    def later(self, text, head=None, **more):
        """The same without waiting for it: a stream read in a thread, with what arrived and when."""
        got = {"text": "", "think": "", "notes": [], "error": None, "status": None, "first": None, "end": None, "t0": time.monotonic(), "usage": None, "finish": None}

        def run():
            try:
                with httpx.stream("POST", self.url, json=self.body(text, stream=True, stream_options={"include_usage": True}, **more), headers=head or self.head(), timeout=60) as r:
                    got["status"], got["headers"] = r.status_code, dict(r.headers)
                    if r.status_code >= 400:
                        got["error"] = json.loads(r.read())
                        return
                    for line in r.iter_lines():
                        if line.startswith(": hoard "):
                            got["notes"].append(json.loads(line[8:]))
                        if not line.startswith("data: ") or line == "data: [DONE]":
                            continue
                        chunk = json.loads(line[6:])
                        if chunk.get("error"):
                            got["error"] = chunk
                            continue
                        got["usage"] = chunk.get("usage") or got["usage"]
                        for c in chunk["choices"]:
                            got["finish"] = c["finish_reason"] or got["finish"]
                            said = (c["delta"].get("content") or "") + (c["delta"].get("reasoning_content") or "")
                            if said and got["first"] is None:
                                got["first"] = time.monotonic() - got["t0"]
                            got["text"] += c["delta"].get("content") or ""
                            got["think"] += c["delta"].get("reasoning_content") or ""
            finally:
                got["end"] = time.monotonic() - got["t0"]

        t = threading.Thread(target=run, daemon=True)
        t.start()
        got["join"] = lambda timeout=30: (t.join(timeout), not t.is_alive())[1]
        return got

    def until(self, check, timeout=10.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.01)
        return False


@pytest.fixture
def house(tmp_path):
    sim = SimModel(speed=10)
    with Served(sim) as server:
        h = House(tmp_path, sim, server)
        h.q.start()
        assert h.q.wait_up(), h.q.error
        yield h
        h.q.stop()


def words(prefix, text):
    return [int(x) for x in re.findall(rf"{prefix}(\d+) ", text)]


# ---------------------------------------------------------------------------------------------- an answer
def test_answers_whole_and_streamed_as_the_server_does(house):
    r = house.ask("uno think=20 write=50")
    whole = r.json()
    assert r.status_code == 200 and whole["object"] == "chat.completion" and whole["choices"][0]["finish_reason"] == "stop"
    assert words("w", whole["choices"][0]["message"]["content"]) == list(range(50))
    assert words("t", whole["choices"][0]["message"]["reasoning_content"]) == list(range(20))
    assert whole["usage"]["completion_tokens"] == 70
    s = house.later("dos think=20 write=50")
    assert s["join"]() and words("w", s["text"]) == list(range(50)) and s["usage"]["completion_tokens"] == 70 and s["finish"] == "stop"
    limited = house.ask("tres think=0 write=90", max_tokens=30, chat_template_kwargs={"thinking": False}).json()
    assert limited["choices"][0]["finish_reason"] == "length" and limited["usage"]["completion_tokens"] == 30
    assert "hoard" not in json.dumps(house.sim.requests) and house.sim.requests[0]["rid"].startswith("q_")


def test_errors_and_other_routes_pass_as_they_are(house):
    assert httpx.get(house.q.address() + "/models").json()["data"][0]["max_model_len"] == 1048576
    r = httpx.post(house.q.address() + "/responses", json={"model": MODEL, "input": "x"}, headers=house.head("codex"))
    assert r.json()["id"] == "resp"
    house.q.gate.ledger.flush()
    row = next(x for x in house.q.spend()["rows"] if x["app"] == "codex")
    assert (row["tokens_in"], row["tokens_out"]) == (11, 7)
    house.sim.status = 422
    assert house.ask("mal").status_code == 422
    house.sim.status = 200
    assert house.ask("x", model="gpt-9").status_code == 404
    assert httpx.post(house.url, content=b"{no").status_code == 400
    house.sim.fail_next = 1
    assert house.ask("tropieza una vez write=5").status_code == 200


# ---------------------------------------------------------------------------------------------- a person comes in
def test_a_person_goes_in_now_and_the_background_goes_on_from_the_same_word(house):
    back = [house.later(f"fondo {i} think=300 write=400", house.head("mopple", "notes", "back"), temperature=0.7) for i in range(6)]
    assert house.until(lambda: len(house.sim.running) == 6 and all(b["think"] for b in back))
    person = house.later("persona think=30 write=60", house.head("faustus", "chat", turn=True))
    assert person["join"]()
    assert person["headers"]["x-hoard-class"] == "person" and words("w", person["text"]) == list(range(60))
    assert house.sim.beside[person["headers"]["x-hoard-ticket"] + "-1"] < 2.5, "it was written with the six beside it"
    q = house.q.queue()
    assert len(q["paused"]) + len(q["waiting"]) == 6 and q["person"]
    assert all(b["join"]() for b in back)
    for b in back:
        assert words("t", b["think"]) == list(range(300)) and words("w", b["text"]) == list(range(400)), "a word is missing or said twice"
        assert b["usage"]["completion_tokens"] == 700 and b["finish"] == "stop" and b["error"] is None
        assert any(n["state"] == "paused" for n in b["notes"])
    assert len(house.sim.aborted) >= 6


def test_a_long_read_in_the_background_does_not_hold_a_person_back(house):
    long = house.later("largo " + "x" * 400_000 + " think=5 write=20", house.head("darwin", "index", "back"))
    assert house.until(lambda: house.sim.reading is not None)
    time.sleep(0.3)
    person = house.later("persona think=5 write=20", house.head("faustus", "chat", turn=True))
    assert person["join"]() and person["first"] < 1.0, person["first"]       # one piece of the read (0.085 s) and its own, not the two seconds left
    assert long["join"]() and words("w", long["text"]) == list(range(20))
    assert house.sim.requests[-1]["rid"].endswith("-2")


def test_what_cannot_be_put_together_again_is_not_cut(house):
    tools = [{"type": "function", "function": {"name": "f", "parameters": {}}}]
    b = house.later("con herramientas think=0 write=300", house.head("faustus", "agent", "back"), tools=tools, chat_template_kwargs={"thinking": False})
    assert house.until(lambda: "w5 " in b["text"])
    person = house.later("persona think=5 write=30", house.head("faustus", "chat", turn=True))
    assert person["join"]() and b["join"]()
    assert words("w", b["text"]) == list(range(300)) and not house.sim.aborted


def test_person_needs_a_turn_and_a_turn_does_not_last(house):
    r = house.ask("dice que es una persona write=5", house.head("prospero", need="person"))
    assert r.headers["x-hoard-class"] == "sight" and r.headers["x-hoard-why"] == "no_turn"
    old = f"page.prospero.{int(time.time()) - 3600}.abcdef12"
    assert house.ask("turno viejo write=5", house.head("prospero", need="person", turn=old)).headers["x-hoard-why"] == "expired"
    turns = Turns()
    now = int(time.time())
    served = [turns.find(f"page.prospero.{now}.abcdef{i:02d}", "prospero")[1] for i in range(9)]
    assert served[:6] == [""] * 6 and set(served[6:]) == {"too_many"}
    same = house.head("writer", turn=True)
    many = [house.later(f"abanico {i} think=60 write=60", same) for i in range(5)]
    assert all(m["join"]() for m in many)
    assert sorted(m["headers"]["x-hoard-class"] for m in many) == ["person"] * 3 + ["sight"] * 2


# ---------------------------------------------------------------------------------------------- the same question
def test_two_that_ask_the_same_share_one_answer_and_later_it_is_remembered(house):
    before = len(house.sim.requests)
    a = house.later("lo mismo think=60 write=100", house.head("writer", "summary"))
    assert house.until(lambda: len(house.sim.requests) == before + 1)
    b = house.later("lo mismo think=60 write=100", house.head("cicero", "summary"))
    whole = house.ask("lo mismo think=60 write=100", house.head("links", "summary"))
    assert a["join"]() and b["join"]()
    assert a["text"] == b["text"] == whole.json()["choices"][0]["message"]["content"] and len(house.sim.requests) == before + 1
    again = house.ask("lo mismo think=60 write=100", house.head("mopple", "summary", "back"))
    assert again.headers["x-hoard-shared"] == "memory" and len(house.sim.requests) == before + 1
    assert again.json()["choices"][0]["message"]["content"] == a["text"]
    # Whoever has just had it and asks again wants another one, and so does a person, and so does who says so.
    assert "x-hoard-shared" not in house.ask("lo mismo think=60 write=100", house.head("mopple", "summary", "back")).headers
    assert "x-hoard-shared" not in house.ask("lo mismo think=60 write=100", house.head("people", "summary", turn=True)).headers
    assert "x-hoard-shared" not in house.ask("lo mismo think=60 write=100", house.head("ledger", "summary", "back", Fresh=1)).headers


def test_one_of_two_leaving_does_not_stop_the_other_and_the_last_one_does(house):
    a = httpx.Client(timeout=30)
    stream = a.stream("POST", house.url, json=house.body("a medias think=200 write=400", stream=True), headers=house.head("writer"))
    r = stream.__enter__()
    lines = r.iter_lines()              # kept: letting go of it closes the answer
    next(lines)
    b = house.later("a medias think=200 write=400", house.head("cicero"))
    assert house.until(lambda: b["think"])
    r.close()
    a.close()
    assert b["join"]() and words("w", b["text"]) == list(range(400)) and not house.sim.aborted
    one = house.later("entre dos think=200 write=300", house.head("writer", "x", Ticket="q_uno"))
    assert house.until(lambda: one["think"])
    two = house.later("entre dos think=200 write=300", house.head("cicero", "x", Ticket="q_dos"))
    assert house.until(lambda: two["think"])
    assert house.q.do("cancel", {"ticket": "q_uno", "mine": True})[0] == 200 and one["join"]() and one["error"]["error"]["code"] == "cancelled"
    assert two["join"]() and words("w", two["text"]) == list(range(300)) and not house.sim.aborted, "its own app stops its own, not the other's"
    c = house.later("cancelada think=400 write=900", house.head("writer", "long", Ticket="q_mia"))
    assert house.until(lambda: c["think"])
    status, out = house.q.do("cancel", {"ticket": "q_mia"})
    assert status == 200 and c["join"]() and c["error"]["error"]["code"] == "cancelled"
    assert house.until(lambda: not house.sim.running and any(x.startswith("q_mia") for x in house.sim.aborted))


# ---------------------------------------------------------------------------------------------- the model goes away
def test_away_it_is_said_at_once_and_the_rest_wait_without_losing_a_word(house):
    b = house.later("sobrevive think=200 write=500", house.head("vulcan", "names", "night"))
    assert house.until(lambda: words("t", b["think"])[-1:] and words("t", b["think"])[-1] > 60)
    house.sim.away, house.seen = True, {"there": False, "why": "unloaded", "back_at": time.time() + 3600}
    for r in list(house.sim.running):
        r.dead = True
        r.out.put_nowait(None)
    assert house.until(lambda: house.q.gate.why == "unloaded")
    t = time.monotonic()
    r = house.ask("persona", house.head("faustus", "chat", turn=True))
    assert r.status_code == 503 and time.monotonic() - t < 0.5
    err = r.json()["error"]
    assert err["code"] == "model_away" and "descargado" in err["message"] and "unloaded" in err["message_en"] and int(r.headers["retry-after"]) >= 3600
    assert httpx.get(house.q.address() + "/models").status_code == 503
    assert house.until(lambda: ("faustus", "chat", True) in house.needed)
    others = [house.later(f"espera {i} think=5 write=20", house.head("kafka", "mail", "back")) for i in range(8)]
    assert house.until(lambda: all(o["notes"] for o in others))
    assert others[0]["notes"][0]["state"] == "away" and "vuelve a las" in others[0]["notes"][0]["es"]
    house.sim.peak = 0
    house.sim.away, house.seen = False, {"there": True, "why": "", "back_at": None}
    assert b["join"](20) and all(o["join"](20) for o in others)
    assert words("t", b["think"]) == list(range(200)) and words("w", b["text"]) == list(range(500))
    assert house.sim.peak <= 3, "they all came back at once"
    assert [k for k, _ in house.events] == ["away", "back"]


# ---------------------------------------------------------------------------------------------- how fast each one goes
def test_a_pace_holds_an_app_back_and_the_accounts_say_what_it_was_good_for(house):
    assert house.q.do("pace", {"app": "mopple", "pace": "nada"})[0] == 400
    house.q.do("pace", {"app": "mopple", "task": "index", "pace": "off"})
    r = house.ask("x", house.head("mopple", "index", "back"))
    assert r.status_code == 429 and r.json()["error"]["code"] == "paused_by_person"
    assert house.ask("otra cosa write=5", house.head("mopple", "notes", "back")).status_code == 200
    house.q.do("pace", {"app": "darwin", "pace": "slow"})
    slow = [house.later(f"lento {i} think=5 write=300", house.head("darwin", "read", "back")) for i in range(3)]
    assert house.until(lambda: any(w["held"] == "slow" for w in house.q.queue()["waiting"]))
    assert len([x for x in house.q.queue()["running"] if x["app"] == "darwin"]) <= 1
    house.q.do("pace", {"app": "darwin", "pace": "normal"})
    assert all(s["join"]() for s in slow)
    house.ask("pieza think=10 write=100", house.head("faustus", "night-piece", "night", Work="p_1"))
    house.q.gate.ledger.flush()
    assert house.q.do("served", {"work": "p_1", "kept": 2, "discarded": 1})[1]["accounts"] == 1
    house.q.do("served", {"work": "p_1", "kept": 3})                         # said again: it replaces, it does not add
    row = next(r for r in house.q.spend()["rows"] if r["task"] == "night-piece")
    assert (row["kept"], row["discarded"], row["calls"]) == (3, 0, 1) and row["seconds"] > 0
    assert any(r["task"] == "index" and r["pace"] == "off" for r in house.q.spend()["rows"])


def test_the_place_and_the_time_are_said_and_hold(house):
    house.q.gate.line.limits.alone = 2
    first = [house.later(f"larga {i} think=0 write=600", house.head("app-a", "big", "back"), chat_template_kwargs={"thinking": False}, max_tokens=600) for i in range(2)]
    assert house.until(lambda: len(house.sim.running) == 2)
    late = [house.later(f"corta {i} think=0 write=100", house.head(f"app-{i}", "small", "back"), max_tokens=100, chat_template_kwargs={"thinking": False}) for i in range(3)]
    assert house.until(lambda: len(house.q.queue()["waiting"]) == 3)
    rows = house.q.queue()["waiting"]
    assert [r["place"] for r in rows] == [1, 2, 3] and rows[0]["es"].startswith("Primero, ") and rows[2]["en"].startswith("Third, ")
    assert rows[0]["eta_s"] <= rows[2]["eta_s"]
    assert all(x["join"](30) for x in first + late)
    assert late[2]["notes"][0]["state"] == "waiting" and late[2]["notes"][0]["ticket"]


def test_the_catalogue_offers_the_door_and_the_tools_tell_it(call, client, services, world):
    """Prometheus gives the address of the queue instead of the server's, and the server's when the queue is not up."""
    world.serving["qwen38-27b-1m"] = {"spark3"}
    direct = next(e for e in call("endpoints")["endpoints"] if e["recipe"] == "qwen38-27b-1m")
    assert "direct_url" not in direct and call("model_queue")["state"] == "off"
    assert services.model_state()["targets"][0]["base_url"] == direct["base_url"]
    call("settings_set", {"queue_port": free(), "queue_host": "127.0.0.1", "queue_limits": {"alone": 4}})
    call("settings_set", {"queue_limits": {"everybody": 4}}, status=400)
    services.modelq.start()
    assert services.modelq.wait_up(), services.modelq.error
    door = next(e for e in call("endpoints")["endpoints"] if e["recipe"] == "qwen38-27b-1m")
    assert door["queue"] and door["direct_url"] == direct["base_url"] and door["base_url"] == services.modelq.address(direct["base_url"])
    assert services.health()["model_queue"]["listening"]
    q = call("model_queue")
    assert q["ok"] and q["limits"]["background"] == 4 and q["url"] == door["base_url"]
    assert call("model_pace", {"app": "mopple", "pace": "night"})["pace"] == "night"
    assert [r for r in call("model_spend", {"days": 7})["rows"] if r["app"] == "mopple"][0]["pace"] == "night"
    assert call("model_served", {"work": "nada", "kept": 1})["accounts"] == 0
    call("model_cancel", {"ticket": "q_ninguna"}, status=404)
    assert client.get("/api/model/spend?days=2").json()["days"] == 2 and client.get("/api/model/recent").json()["calls"] == []
    assert client.post("/api/model/pace", json={"app": "mopple", "pace": "normal"}).json()["ok"]
    services.modelq.stop()
    assert "direct_url" not in next(e for e in call("endpoints")["endpoints"] if e["recipe"] == "qwen38-27b-1m")


# ---------------------------------------------------------------------------------------------- the rules, without a server
class Clock:
    def __init__(self):
        self.t = 1_797_900_000.0

    def __call__(self):
        return self.t


def _call(line, clock, name, cls, out=700, prompt=500, **more):
    return line.add(Call(name, more.pop("app", name), more.pop("task", "x"), cls, Estimate(prompt, more.pop("cached", 0), out), clock(), pausable=lambda: True, **more))


def _apply(line, plan):
    go, stop = plan
    for c in stop:
        line.stepped_aside(c)
    for c in go:
        line.started(c)
    return [c.ticket for c in go], [c.ticket for c in stop]


def test_rules_of_the_line():
    clock = Clock()
    line = Line(Rates(), Limits(), clock=clock)
    for i in range(20):
        _call(line, clock, f"b{i}", "back", app="uno" if i < 15 else "dos")
    go, _ = _apply(line, line.plan())
    assert len(go) == 12 and sum(1 for g in go if int(g[1:]) >= 15) == 5, "an app that asks for a lot does not close the door to another"
    p = _call(line, clock, "p", "person")
    go, stop = _apply(line, line.plan())
    assert go == ["p"] and len(stop) == 12
    clock.t += 5
    s = _call(line, clock, "s", "sight")
    assert _apply(line, line.plan())[0] == ["s"], "what is on screen does not wait behind the background"
    line.ended(p)
    line.ended(s)
    assert _apply(line, line.plan())[0] == [], "between two steps of a turn nobody goes in"
    clock.t += 4
    assert len(_apply(line, line.plan())[0]) == 3, "with somebody around, a handful"
    clock.t += 400
    assert len(_apply(line, line.plan())[0]) == 9


def test_an_app_that_was_slowed_down_goes_one_at_a_time_even_when_several_wait():
    clock = Clock()
    line = Line(Rates(), Limits(), clock=clock)
    line.pace = lambda app, task="": "slow" if app == "darwin" else "normal"
    for i in range(3):
        _call(line, clock, f"s{i}", "back", app="darwin")
    assert _apply(line, line.plan())[0] == ["s0"]
    assert [c.held for c in line.waiting()] == ["slow", "slow"]


def test_what_waits_for_long_behind_a_person_gets_one_place():
    clock = Clock()
    line = Line(Rates(), Limits(), clock=clock)
    _call(line, clock, "p", "person", out=10**6)
    _apply(line, line.plan())
    _call(line, clock, "b1", "back")
    _call(line, clock, "b2", "back")
    assert _apply(line, line.plan()) == ([], [])
    clock.t += 601
    assert _apply(line, line.plan()) == (["b1"], [])
    clock.t += 30
    assert _apply(line, line.plan()) == ([], []), "it is left alone for a minute"
    clock.t += 40
    line.plan()
    assert _apply(line, line.plan())[1] == ["b1"]


def test_a_time_gets_closer_and_the_night_gives_way():
    clock = Clock()
    line = Line(Rates(), Limits(alone=2), clock=clock)
    _call(line, clock, "n1", "night", out=5000)
    _call(line, clock, "n2", "night", out=5000)
    assert len(_apply(line, line.plan())[0]) == 2
    _call(line, clock, "d", "due", due=clock() + 3600)
    go, stop = _apply(line, line.plan())
    assert go == ["d"] and len(stop) == 1
    line.ended(next(c for c in line.calls if c.ticket == "d"))
    clock.t += 1
    _call(line, clock, "p", "person", out=10**6)
    _call(line, clock, "soon", "due", due=clock() + 40)
    assert "soon" in _apply(line, line.plan())[0], "with the time it needs and no more, it goes in beside the person"


def test_started_with_nothing_loaded_it_opens_for_the_house_and_says_which_model(tmp_path, monkeypatch):
    """Prometheus may start with the Sparks unloaded and the model come hours later: the door is the same all along."""
    import prometheus_hoard.modelq as modelq

    here = {"now": False}
    monkeypatch.setattr(modelq, "is_here", lambda host: host in ("127.0.0.1", "localhost") or (here["now"] and host == "10.9.8.7"))
    state = {"targets": [], "why": "unloaded", "back_at": None, "usual": None}
    conf = {"queue_enabled": True, "queue_port": free(), "queue_host": "", "queue_public_url": "", "queue_limits": {}}
    q = ModelQueue(tmp_path / "q.sqlite3", lambda: state, conf)
    empty = {"endpoints": [], "chat": {"first": None}}
    q.start()
    try:
        assert q.wait_up() and q.host == "127.0.0.1" and q.catalog(empty) == empty, "nothing is known of any model"
        r = httpx.post(q.address() + "/chat/completions", json={"model": MODEL, "messages": []}, headers={"X-Hoard-App": "writer", "X-Hoard-Class": "sight"})
        assert r.status_code == 503 and r.json()["error"]["message"] == "Modelo descargado"
        state["usual"], here["now"] = {"key": "ds", "base_url": "http://10.9.8.7:8888/v1", "models": [MODEL], "engine": "sglang"}, True
        end = time.monotonic() + 12
        while time.monotonic() < end and not (q.host == "0.0.0.0" and q.listening):
            time.sleep(0.05)
        assert q.host == "0.0.0.0", "it was left open only for this machine"
        said = q.catalog(empty)["queue"]
        assert said == {"base_url": f"http://10.9.8.7:{conf['queue_port']}/v1", "models": [MODEL], "recipe": "ds", "ready": False, "why": "unloaded", "back_at": None}
        assert q.queue()["model"] == MODEL and q.queue()["state"] == "away"
    finally:
        q.stop()


def test_nobody_is_kept_hanging_for_a_model_that_is_not_coming(house, monkeypatch):
    from prometheus_hoard.modelq import gate

    def away(**seen):
        house.sim.away, house.seen = True, {"there": False, "why": "unloaded", "back_at": None, **seen}
        assert house.until(lambda: not house.q.gate.ready and house.q.gate.back_at == house.seen["back_at"])

    away(back_at=time.time() + 5 * 3600)
    late = house.later("tarde", house.head("kafka", "mail", "back"))
    assert late["join"](8) and late["error"]["error"]["code"] == "model_away" and late["error"]["error"]["retry_after"] > 4 * 3600, "it comes later than it can wait"
    night = house.later("de noche", house.head("faustus", "night-piece", "night"))
    assert house.until(lambda: night["notes"]) and night["error"] is None, "the night does wait for it"
    monkeypatch.setattr(gate, "NOBODY_KNOWS_S", 0.6)
    away()
    assert night["join"](8) and night["error"]["error"]["code"] == "model_away"

    began = time.monotonic()
    unsaid = house.ask("sin decir nada", house.head("links", "tidy"))
    assert (unsaid.status_code, unsaid.json()["error"]["code"]) == (503, "model_away") and time.monotonic() - began < 2, "it never said it could wait: its app may do it another way"
    away(back_at=time.time() + 60)
    soon = house.later("sin decir nada, casi", house.head("links", "tidy"))
    assert house.until(lambda: soon["notes"]) and soon["error"] is None, "it is about to be there"
    house.sim.away, house.seen = False, {"there": True, "why": "", "back_at": None}
    assert soon["join"](8) and soon["error"] is None and soon["text"]
