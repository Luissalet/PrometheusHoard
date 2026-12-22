"""Models at a time: nothing is forgotten, also across a restart, and a workshop is closed properly first."""
import time
from datetime import datetime

import pytest

from prometheus_hoard.errors import SparkError
from prometheus_hoard.plans import LATE_S, Plans, parse_when

QWEN = "qwen38-27b-1m"


class Clock:
    def __init__(self):
        self.t = time.time()

    def __call__(self):
        return self.t


@pytest.fixture
def plans(services):
    told = []
    p = Plans(services.cluster, services.recipes, services.config.data_dir / "plans.json", workshop=services.workshop, emit=services.emit,
              notifier=lambda title, body, **kw: told.append((title, body, kw)), clock=Clock())
    p.told = told
    services.plans = p
    return p


def settle(plans, plan_id, *states, timeout=40):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        plans.tick()
        p = plans.get(plan_id)
        if p["state"] in states:
            return p
        time.sleep(0.05)
    raise AssertionError((p["state"], p["error"]))


def state(services, name):
    return next(d["state"] for d in services.recipes.deployments() if d["recipe"] == name)


def test_times():
    now = datetime(2026, 12, 22, 6, 30).timestamp()
    assert parse_when("07:00", now) == now + 1800
    assert parse_when("06:30", now) == now + 86400
    assert parse_when("+90m", now) == now + 5400
    assert parse_when("2026-12-22T08:30", now) == now + 7200
    assert parse_when(now, now) == now
    with pytest.raises(SparkError):
        parse_when("mañana", now)


def test_a_model_loads_and_unloads_at_its_time(services, plans):
    p = plans.add(QWEN, "load", "+2h")
    plans.tick()
    assert plans.get(p["id"])["state"] == "scheduled" and state(services, QWEN) == "stopped" and services.overview()["plans"][0]["id"] == p["id"]
    plans.clock.t += 7201
    settle(plans, p["id"], "done")
    assert state(services, QWEN) == "running"
    assert "ya responde" in plans.told[0][0] and plans.told[0][2]["thing"].endswith("/plan/" + p["id"])
    assert plans.list() == [] and plans.list(ended=True)[0]["id"] == p["id"]
    q = plans.add(QWEN, "unload", "+1m")
    plans.clock.t += 61
    settle(plans, q["id"], "done")
    assert state(services, QWEN) == "stopped"


def test_asking_twice_moves_the_plan(plans):
    a = plans.add("glm53-tp3", "load", "+2h")
    b = plans.add("glm53-tp3", "load", "+3h")
    assert a["id"] == b["id"] and b["at"] == plans.clock.t + 10800 and len(plans.list()) == 1
    assert plans.cancel(a["id"])["state"] == "cancelled" and plans.list() == []


def test_a_plan_survives_a_restart(services, plans):
    p = plans.add(QWEN, "load", "+1h")
    again = Plans(services.cluster, services.recipes, plans.path, workshop=services.workshop, clock=plans.clock)
    plans.clock.t += 3601
    settle(again, p["id"], "done")
    assert state(services, QWEN) == "running"


def test_a_workshop_is_closed_before_loading(services, plans, monkeypatch):
    asked = []
    monkeypatch.setattr(services.workshop, "outlook", lambda: {"modes": {"spark3": "workshop"}, "changing": bool(asked) and len(asked) < 2})
    monkeypatch.setattr(services.workshop, "close", lambda **kw: (asked.append(kw), services.recipes.start(kw["recipe"])))
    p = plans.add(QWEN, "load", "+1m")
    plans.clock.t += 61
    for _ in range(3):
        plans.tick()
    assert len(asked) == 1 and asked[0]["recipe"] == QWEN and asked[0]["why"] == "plan"
    asked.append(None)
    settle(plans, p["id"], "done")


def test_a_spark_that_is_off_is_tried_again_then_reported(services, plans, world):
    p = plans.add(QWEN, "load", "+1m")
    world.power["spark3"] = "off"
    services.cluster.probe_all()
    plans.clock.t += 61
    plans.tick()
    waiting = plans.get(p["id"])
    assert waiting["state"] == "loading" and "not online" in waiting["error"]
    plans.clock.t += LATE_S + 61
    plans.tick()
    assert plans.get(p["id"])["state"] == "failed" and plans.list()[0]["id"] == p["id"] and plans.told[-1][2]["priority"] == "high"
    world.power.pop("spark3")
    services.cluster.probe_all()
    plans.retry(p["id"])
    settle(plans, p["id"], "done")
    assert state(services, QWEN) == "running"


def test_unloaded_by_hand_while_loading_is_respected(services, plans, monkeypatch):
    monkeypatch.setattr(services.recipes, "ready", lambda *a, **k: {"up": False})
    monkeypatch.setattr(services.recipes, "owned", lambda *a, **k: {"up": False})
    p = plans.add(QWEN, "load", "+0m")
    for _ in range(200):
        plans.tick()
        if (services.recipes.state.get(QWEN) or {}).get("step") == "wait":
            break
        time.sleep(0.05)
    services.recipes.stop(QWEN)
    plans.clock.t = time.time()
    assert settle(plans, p["id"], "cancelled") and not plans.told


def test_tools(call):
    q = call("deploy_at", {"recipe": QWEN, "at": "+1h", "action": "load"})
    assert call("plans_list")["plans"][0]["title"]
    assert call("plan_change", {"plan": q["id"], "at": "+2h"})["at"] > q["at"]
    assert call("plan_cancel", {"plan": q["id"]})["state"] == "cancelled"
    call("plan_change", {"plan": q["id"], "at": "+3h"}, 409)
    call("plan_retry", {"plan": q["id"]}, 409)
    call("deploy_at", {"recipe": "nope", "at": "+1h"}, 404)
