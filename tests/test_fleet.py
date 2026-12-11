"""Cross-surface checks for recipe comparisons and incident investigations."""
from copy import deepcopy

from prometheus_hoard.serving import Serving

SMALL = "qwen38-27b-1m"
MAIN = "glm53-tp3"


def test_options_share_probes_and_preserve_the_cluster(call, services, world, monkeypatch):
    world.serving[SMALL] = {"spark3"}
    call("settings_set", {"default_endpoint": SMALL})
    before = deepcopy((world.jobs, world.serving, services.recipes.state))
    probes = []
    for key in ["deployments", "detected"]:
        fn = getattr(services.recipes, key)
        monkeypatch.setattr(services.recipes, key, lambda *a, k=key, f=fn, **kw: probes.append(k) or f(*a, **kw))
    data = call("deploy_options")
    assert probes == ["deployments", "detected"]
    rows = {r["recipe"]: r for r in data["options"]}
    assert rows[MAIN]["preferred_conflict"] == SMALL and rows[SMALL]["preferred"]
    assert rows[MAIN]["activity"] == rows[SMALL]["activity"]
    assert rows[MAIN]["activity"][0]["running"] is None
    assert {r["checked"] for r in rows.values()} == {data["checked"]}
    result = call("deploy_options", {"kind": "chat", "min_context": 1000, "available_only": True, "node": "spark3"})
    keys = [r["recipe"] for r in result["options"]]
    assert keys[0] == SMALL and MAIN not in keys
    for args in ({"node": "absent"}, {"kind": "absent"}, {"min_context": 10**12}):
        assert not call("deploy_options", args)["options"]
    assert before == (world.jobs, world.serving, services.recipes.state)


def test_activity_distinguishes_zero_missing_failure_stale_and_changed_url(tmp_path):
    clock = [1000]
    info = {"recipe": SMALL, "base_url": "http://example.test/v1"}
    page = "vllm:num_requests_running 0\nvllm:num_requests_waiting 3\n"
    sv = Serving(lambda: [dict(info)], tmp_path / "store.json", getter=lambda *a: (200, page), clock=lambda: clock[0])
    try:
        sv.poll_once()
        data = sv.activity()[SMALL]
        assert data["fresh"] and data["running"] == 0 and data["waiting"] == 3
        clock[0] += 30
        assert not sv.activity()[SMALL]["fresh"] and sv.summary()[SMALL]["running"] is None
        page = "vllm:num_requests_running 1\n"
        sv.poll_once()
        assert sv.activity()[SMALL]["waiting"] is None
        sv.get = lambda *a: (500, "")
        clock[0] += 11
        sv.poll_once()
        assert not sv.activity()[SMALL]["fresh"]
        info["base_url"] = "http://other.test/v1"
        sv.refresh_list()
        assert not sv.activity() and sv.summary()[SMALL]["running"] is None
    finally:
        sv.stop()


def test_preview_only_reports_recent_activity_of_matching_server(call, services, world, monkeypatch):
    world.serving[SMALL] = {"spark3"}
    url = services.recipes.get(SMALL)["base_url"]
    gauge = {"running": 0, "waiting": 2, "fresh": True, "base_url": url}
    monkeypatch.setattr(services.serving, "activity", lambda: {SMALL: gauge})

    def read():
        return call("deploy_preview", {"recipe": MAIN})["activity"][0]

    assert read() == {"recipe": SMALL, "running": 0, "waiting": 2, "uri": "hoard://prometheus/serving/" + SMALL}
    gauge["fresh"] = False
    assert read()["running"] is None
    gauge.update(fresh=True, base_url="elsewhere")
    assert read()["waiting"] is None


def test_server_history_gpu_window_and_concurrent_review(call, services, client):
    a = services.alerts
    start = int(a.clock()) - 3000
    a._open("server:demo", "server", "demo", "Demo", started=start, error="", expected=False,
            node="spark1", nodes=["spark1", "spark2"])
    a._close("server:demo")
    a.incidents[-1]["ended"] = start + 30
    a._open("spark:demo", "spark", "demo", "Spark", started=start+10, error="", expected=False)
    for i, dt in enumerate([31, -900, -901, 29, 931, 1]):
        services.xid.events.append({"id": str(i), "t": start+dt, "node": "spark2" if dt != 1 else "spark3",
                                    "kind": "xid", "xid": 79, "stamp": "date" if dt != 29 else "", "line": "raw"})
    filtered = call("alerts", {"recipe": "demo", "limit": 1})
    assert filtered["count"] == 1 and not filtered["active"]
    assert client.get("/api/alerts?recipe=demo").json()["incidents"] == filtered["incidents"]
    args = {"incident_id": filtered["incidents"][0]["id"]}
    events = call("incident_context", args)["gpu_events"]
    assert [e["phase"] for e in events] == ["before", "during", "after"]
    assert events[1]["observed_only"] and not events[0]["observed_only"] and all("line" not in e for e in events)
    save = {**args, "reviewed": True, "note": "First", "expected_updated": 0}
    saved = call("incident_review", save)
    call("incident_review", {**save, "note": "Other"}, status=409)
    assert call("incident_context", args)["incident"]["review"]["note"] == "First"
    call("incident_review", {**save, "note": "Other", "expected_updated": saved["review"]["updated"]})
