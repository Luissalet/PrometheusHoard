import threading

from prometheus_hoard.hoard_link import where


def test_copilot_info_does_not_discover_destinations(client, monkeypatch):
    attempted = threading.Event()

    def discover(*args, **kwargs):
        attempted.set()
        return []

    monkeypatch.setattr(where, "faustus_urls", discover)
    response = client.get("/api/copilot/info")

    assert response.status_code == 200
    assert response.json()["app_id"] == "prometheus"
    assert response.json()["settings_url"] is None
    assert not attempted.is_set()

    assert response.json()["destination"] == "unknown"
    assert client.get("/api/copilot/info?recheck=1").status_code == 503
    assert attempted.is_set()
    assert "/api/copilot/info?recheck=1" in client.get("/api/copilot/launcher.js").text
