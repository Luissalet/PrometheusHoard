"""Heat watch: the advice for long runs, its levels going up and down, and the heat incidents."""
import time

import pytest


@pytest.fixture
def heat(services, world):
    """Feed temperatures of one Spark at chosen seconds and read the advice then."""
    base = time.time()
    clock = {"t": base}
    services.thermal.clock = lambda: clock["t"]
    services.alerts.clock = lambda: clock["t"]
    for node in services.cluster.enabled():
        node.history.clear()

    def feed(node_id, second, temp, throttled=False):
        clock["t"] = base + second
        for node in services.cluster.enabled():
            value = temp if node.id == node_id else 60.0
            node.history.append({"t": clock["t"], "temp": value})
            node.metrics["gpu"]["thermal_throttle"] = throttled and node.id == node_id
        services.thermal.check()
        return services.thermal.status()

    return feed


def test_two_readings_raise_the_level_and_one_does_not(heat):
    assert heat("spark2", 0, 70)["advice"] == "go"
    assert heat("spark2", 15, 95)["advice"] == "go"
    assert heat("spark2", 30, 80)["advice"] == "go"
    assert heat("spark2", 45, 89)["advice"] == "go"
    out = heat("spark2", 60, 90)
    assert out["advice"] == "slow" and out["because"] == ["spark2"] and out["hottest"] == {"id": "spark2", "name": "Spark2", "temp_c": 90.0}
    assert heat("spark2", 75, 93)["advice"] == "slow"
    assert heat("spark2", 90, 92)["advice"] == "pause"


def test_it_goes_down_one_step_at_a_time_only_after_cooling_for_two_minutes(heat):
    for second, temp in ((0, 93), (15, 93)):
        out = heat("spark1", second, temp)
    assert out["advice"] == "pause"
    levels = [heat("spark1", second, 85)["advice"] for second in range(30, 200, 15)]
    assert levels[0] == "pause" and levels[-1] == "slow"                  # under 88 but over 82: half way
    levels = [heat("spark1", second, 78)["advice"] for second in range(200, 360, 15)]
    assert levels[0] == "slow" and levels[-1] == "go"


def test_a_gpu_that_lowers_its_clocks_by_heat_means_slow_whatever_the_number(heat):
    assert heat("spark3", 0, 84, throttled=True)["advice"] == "slow"


def test_heat_opens_one_incident_that_rises_and_closes(heat, services, call):
    sent = []
    services.alerts.notifier = lambda title, body, **kw: sent.append((title, kw["priority"], kw["dedupe_key"])) or {"ok": True}
    for second, temp in ((0, 89), (15, 89), (30, 94), (45, 94)):
        heat("spark2", second, temp)
    active = call("alerts")["active"]
    assert len(active) == 1 and active[0]["kind"] == "heat" and active[0]["level"] == "pause" and active[0]["peak_c"] == 94
    assert [s[1] for s in sent] == ["normal", "high"] and "bajar el ritmo" in sent[0][0] and "parar la carga" in sent[1][0] and sent[0][2] != sent[1][2]
    for second in range(60, 600, 15):
        heat("spark2", second, 70)
    out = call("alerts")
    assert out["active"] == [] and out["incidents"][0]["ended"] and sent[-1][0] == "Spark2 ya se ha enfriado"
    assert {e["type"] for e in services.recent_events()} >= {"alert.spark_hot", "alert.spark_cool"}


def test_the_tool_and_the_route_answer_for_one_spark_or_a_recipe(services, world, call, client):
    world.temps["spark2"] = 91.0
    services.cluster.probe_all()
    services.cluster.probe_all()
    assert call("thermal_status")["advice"] == "slow"
    assert call("thermal_status", {"node": "spark1"})["advice"] == "go"
    recipe = next(r for r in services.recipes.list() if "invalid" not in r and "spark2" in r["nodes"])
    assert "spark2" in [s["id"] for s in call("thermal_status", {"recipe": recipe["name"]})["sparks"]]
    assert client.get("/api/thermal", params={"node": "spark2"}).json()["sparks"][0]["temp_c"] == 91.0
    assert client.get("/api/overview").json()["thermal"]["rule"] == {"resume_c": 82.0, "slow_c": 88.0, "pause_c": 92.0}


def test_a_spark_without_recent_readings_is_unknown_and_the_rule_keeps_its_order(services, call):
    services.cluster.probe_all()
    services.thermal.clock = lambda: time.time() + 600
    out = call("thermal_status")
    assert out["advice"] == "unknown" and out["unknown"] == ["spark1", "spark2", "spark3"]
    with pytest.raises(ValueError):
        services.settings.update({"thermal_slow_c": 95})
