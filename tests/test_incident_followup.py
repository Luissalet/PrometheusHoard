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
