import sqlite3
import threading

import pytest

from prometheus_hoard.history import MetricsStore


def test_cluster_poller_recovers_after_interval_read_fails(services, monkeypatch, caplog):
    cluster = services.cluster
    real_interval = cluster._interval
    probes = []
    waits = []

    def probe():
        probes.append(1)
        if len(probes) == 2:
            cluster._stop.set()

    def interval():
        if len(probes) == 1:
            raise OSError("poll interval temporarily unavailable")
        return real_interval()

    def wait(seconds):
        waits.append(seconds)
        return cluster._stop.is_set()

    monkeypatch.setattr(cluster, "probe_all", probe)
    monkeypatch.setattr(cluster, "_interval", interval)
    monkeypatch.setattr(cluster._stop, "wait", wait)

    cluster._loop()

    assert probes == [1, 1]
    assert len(waits) == 1 and waits[0] > 0
    assert "poll interval temporarily unavailable" in caplog.text


def test_service_shutdown_closes_remaining_components_on_error(services, monkeypatch):
    xid_stop = services.xid.stop
    metrics_close = services.metrics.close
    metrics_closed = threading.Event()

    def fail():
        xid_stop()
        raise OSError("collector shutdown failed")

    def close_metrics():
        metrics_close()
        metrics_closed.set()

    with monkeypatch.context() as patch:
        patch.setattr(services.xid, "stop", fail)
        patch.setattr(services.metrics, "close", close_metrics)
        with pytest.raises(OSError, match="collector shutdown failed"):
            services.stop()

    assert metrics_closed.is_set()


def test_metrics_close_releases_database_after_flush_fails(tmp_path, monkeypatch):
    store = MetricsStore(tmp_path / "history.sqlite3")

    def fail():
        raise sqlite3.OperationalError("history flush failed")

    with monkeypatch.context() as patch:
        patch.setattr(store, "flush", fail)
        store.close()

    try:
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            store._db.execute("SELECT 1")
    finally:
        store.close()
