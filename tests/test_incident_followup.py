from prometheus_hoard.alerts import Alerts


def test_incident_review_is_shared_and_survives_recovery(call, client, services):
    alerts = services.alerts
    alerts._open("spark:demo", "spark", "demo", "Test node", started=alerts.clock() - 10,
                 error="Sample outage", expected=False, node="demo")
    item = call("alerts")["active"][0]
    assert "review" not in item
    args = {"incident_id": item["id"], "reviewed": True, "note": "Checked the power supply."}
    response = client.post("/api/agent/call", json={"name": "incident_review", "arguments": args},
                           headers={"Authorization": f"Bearer {services.token}"})
    assert response.status_code == 200
    updated = call("alerts")["active"][0]
    assert updated["review"]["reviewed"] and updated["review"]["note"] == args["note"]
    assert updated["ended"] is None

    alerts._close(item["key"])
    restored = Alerts(alerts.cluster, alerts.recipes, alerts.path, alerts.options)
    recovered = restored.snapshot()["incidents"][0]
    assert recovered["ended"] is not None
    assert recovered["review"] == updated["review"]
    call("incident_review", {**args, "incident_id": "missing"}, status=404)


def test_publish_incident_sends_only_saved_procedure_and_reuses_version(call, services, monkeypatch):
    from prometheus_hoard.incident_tools import fam_know

    alerts = services.alerts
    alerts._open("spark:demo", "spark", "demo", "Archive Diagnostics", started=alerts.clock(),
                 error="Raw outage details", expected=False, node="demo")
    item = call("alerts")["active"][0]
    args = {"incident_id": item["id"]}
    call("incident_publish", args, status=400)

    wire = []

    def remember(item, *, idempotency_key, timeout_s):
        wire.append((item, idempotency_key))
        return {"ok": True, "result": {"item": {"uri": item["uri"]}}}

    monkeypatch.setattr(fam_know, "remember", remember)
    review = {**args, "reviewed": True, "note": "Check the power supply before retrying."}
    stamp = alerts.clock()
    monkeypatch.setattr(alerts, "clock", lambda: stamp)
    saved = call("incident_review", review)
    version = {**args, "expected_updated": saved["review"]["updated"]}
    published = call("incident_publish", version)
    call("incident_review", review)
    assert call("incident_publish", args) == published
    assert wire[0] == wire[1]
    assert wire[0][0] == {
        "uri": published["uri"], "kind": "procedure", "title": item["name"], "text": review["note"],
        "by_app": "prometheus", "meta": {"incident_uri": "hoard://prometheus/incident/" + item["id"]},
    }
    call("incident_review", {**review, "note": "Compare the last two readings."})
    call("incident_publish", version, status=409)
    assert len(wire) == 2  # no dispatch or queuing of an unexpected version
    assert call("incident_publish", args)["uri"] == published["uri"]
    assert wire[2][1] != wire[1][1]
