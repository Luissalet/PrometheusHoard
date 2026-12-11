"""Regression tests for the incident watcher and per-minute evidence."""

import time

import pytest


@pytest.mark.parametrize("health", [{}, {"up": False, "verifying": True}])
def test_pending_reading_keeps_the_same_incident(services, monkeypatch, health):
    alerts = services.alerts
    alerts._open("server:demo", "server", "demo", "Demo", started=alerts.clock() - 150,
                 error="down", expected=False, node="spark1")
    incident = alerts.active()[0]
    services.recipes.state["demo"] = {"state": "running"}
    row = {"recipe": "demo", "title": "Demo", "health": health}
    monkeypatch.setattr(services.recipes, "deployments", lambda **kw: [row])
    monkeypatch.setattr(services.recipes, "detected", lambda deps: [])
    alerts.check()
    assert alerts.active() == [incident]
    services.recipes.state["demo"] = {"state": "starting"}
    row["health"] = {"up": False}
    alerts.check()
    assert alerts.active() == [incident]
    row["health"] = {"up": True}
    alerts.check()
    assert not alerts.active()
    assert alerts.get(incident["id"])["ended"] and "note" not in alerts.get(incident["id"])


def test_watcher_captures_workers_and_ignores_failed_discovery(services, monkeypatch):
    alerts = services.alerts
    services.recipes.state["demo"] = {"state": "running"}
    row = {"recipe": "demo", "title": "Demo", "health": {"up": False}, "head": "spark1",
           "nodes": ["spark1", "spark2"]}
    monkeypatch.setattr(services.recipes, "deployments", lambda **kw: [row])
    monkeypatch.setattr(services.recipes, "detected", lambda deps: [])
    now = time.time()
    alerts.check()
    alerts.clock = lambda: now + 180
    alerts.check()
    incident = alerts.active()[0]
    assert incident["nodes"] == ["spark1", "spark2"]

    def failed(**kw):
        raise OSError("read failed")

    monkeypatch.setattr(services.recipes, "deployments", failed)
    alerts.check()
    assert alerts.active() == [incident]
    monkeypatch.setattr(services.recipes, "deployments", lambda **kw: [])
    alerts.check()
    assert alerts.get(incident["id"])["note"] == "gone"


def test_context_uses_recorded_workers_and_non_overlapping_minutes(call, services):
    alerts = services.alerts
    t = int(time.time() // 60) * 60 - 3600
    alerts.clock = lambda: t + 61
    alerts._open("server:demo", "server", "demo", "Demo", started=t + 30,
                 error="timeout", expected=False, node="spark1", nodes=["spark1", "spark2"])
    args = {"incident_id": alerts.active()[0]["id"]}
    for offset, gpu in [(-960, 100), (-60, 0), (0, 64), (60, 81), (120, 25), (1020, 95)]:
        services.metrics.add("spark2", {"t": t + offset, "gpu": gpu})
    alerts._open("spark:spark2", "spark", "spark2", "Worker", started=t + 60,
                 error="offline", expected=False, node="spark2")
    alerts._open("spark:spark3", "spark", "spark3", "Unrelated", started=t + 60,
                 error="offline", expected=False, node="spark3")
    alerts._close("server:demo", note="gone")
    alerts.clock = lambda: t + 1800
    result = call("incident_context", args)
    assert result["status"] == "gone" and result["uri"].endswith("/incident/" + args["incident_id"])
    assert [i["name"] for i in result["overlaps"]] == ["Worker"]
    assert any(i["id"] == args["incident_id"] for i in call("alerts", {"node": "spark2"})["incidents"])
    assert not any(i["id"] == args["incident_id"] for i in call("alerts", {"node": "spark3"})["incidents"])
    before, during, after = result["periods"]
    assert [p["stats"]["spark2"]["gpu_max"] for p in (before, during, after)] == [0, 81, 25]
    assert [p["stats"]["spark2"]["minutes_total"] for p in (before, during, after)] == [15, 2, 15]
    assert during["stats"]["spark1"]["minutes"] == 0
    assert during["stats"]["spark1"]["gpu_max"] is None
    assert during["stats"]["spark2"]["minutes"] == 2


def test_context_of_legacy_incident_has_no_future_readings(services, call):
    alerts = services.alerts
    t = int(time.time() // 60) * 60
    alerts.clock = lambda: t + 10
    alerts._open("spark:old", "spark", "old", "Former Spark", started=t + 5, error="", expected=True, node="old")
    args = {"incident_id": alerts.active()[0]["id"]}
    result = call("incident_context", args)
    assert result["status"] == "open"
    assert [p["phase"] for p in result["periods"]] == ["before", "during"]
    assert result["periods"][1]["stats"]["old"]["minutes_total"] == 1
    alerts._close("spark:old")
    assert call("incident_context", args)["status"] == "recovered"
    assert len(call("incident_context", args)["periods"]) == 2
    call("incident_context", {"incident_id": "absent"}, status=404)
