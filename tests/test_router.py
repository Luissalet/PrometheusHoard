"""Request routing between replicas of the same model: ranking by queue and GPU pressure, the single OpenAI URL, failover."""

import json

import httpx

from prometheus_hoard.serving import aggregate, parse_metrics

PC = {"name": "PC prueba", "base_url": "http://pc.test:8080/v1", "models": ["qwen3.8-27b"], "served": "qwen-local"}


def _extra_pages(waiting: int):
    def get(url, timeout=2.0):
        if url.endswith("/v1/models"):
            return 200, '{"data": [{"id": "qwen-local"}]}'
        if url.endswith("/metrics"):
            return 200, f"llamacpp:requests_processing 1\nllamacpp:requests_deferred {waiting}\nllamacpp:kv_cache_usage_ratio 0.5\n"
        return 404, ""
    return get


def test_sglang_and_llamacpp_metrics_feed_the_same_figures():
    sg = ('sglang:num_running_reqs{tp_rank="0"} 3.0\nsglang:num_queue_reqs{tp_rank="0"} 2.0\nsglang:token_usage{tp_rank="0"} 0.25\n'
          'sglang:generation_tokens_total 1200.0\nsglang:num_requests_total 7.0\nsglang:cached_tokens_total 40.0\n')
    s = aggregate(parse_metrics(sg))
    assert (s["running"], s["waiting"], s["kv"], s["gen"], s["req"], s["cached"]) == (3.0, 2.0, 0.25, 1200.0, 7.0, 40.0)
    ll = aggregate(parse_metrics("llamacpp:requests_processing 1\nllamacpp:requests_deferred 4\nllamacpp:tokens_predicted_total 9\n"))
    assert (ll["running"], ll["waiting"], ll["gen"]) == (1.0, 4.0, 9.0)


def test_single_replica_is_ranked_but_not_advertised(call, world):
    world.serving["qwen38-27b-1m"] = {"spark3"}
    pick = call("router_pick", {"model": "qwen3.8-27b"})
    assert pick["replicas"] == 1 and pick["best"]["key"] == "qwen38-27b-1m"
    assert pick["router_url"].endswith("/router/v1") and pick["use"]["model"] == "qwen3.8-27b"
    assert not any(e.get("router") for e in call("endpoints")["endpoints"])
    assert call("router_pick", {"model": "nothing"})["candidates"] == []


def test_two_replicas_rank_by_pressure_and_are_advertised_first(call, services, world):
    world.serving["qwen38-27b-1m"] = {"spark3"}
    services.router.get = _extra_pages(waiting=5)
    call("settings_set", {"router_extra": [PC], "router_public_url": "http://prometheus.test:5205"})
    pick = call("router_pick", {"model": "qwen3.8-27b"})
    assert [c["key"] for c in pick["candidates"]] == ["qwen38-27b-1m", "extra-pc-prueba"]
    pc = pick["candidates"][1]
    assert pc["pressure"]["waiting"] == 5 and pc["served"] == "qwen-local" and "5 en cola" in pc["why"]
    cat = call("endpoints")
    first = cat["endpoints"][0]
    assert first["router"] and first["base_url"] == "http://prometheus.test:5205/router/v1"
    assert first["replicas"] == ["qwen38-27b-1m", "extra-pc-prueba"] and cat["chat"]["first"] == first["recipe"]
    services.router.get = _extra_pages(waiting=0)
    services.router._scrape.clear()
    for _ in range(3):
        services.router.started("qwen38-27b-1m", "qwen3.8-27b", pick, [])
    assert call("router_pick", {"model": "qwen3.8-27b"})["best"]["key"] == "extra-pc-prueba"   # three in flight outweigh the PC's load
    call("settings_set", {"router_advertise": "never"})
    assert not any(e.get("router") for e in call("endpoints")["endpoints"])


def test_proxy_fails_over_and_rewrites_the_model_name(call, client, services, world):
    world.serving["qwen38-27b-1m"] = {"spark3"}
    services.router.get = _extra_pages(waiting=9)
    call("settings_set", {"router_extra": [PC]})
    seen = []

    def upstream(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host != "pc.test":
            raise httpx.ConnectError("refused", request=request)
        body = json.dumps({"echo": json.loads(request.content)["model"]}).encode()
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=httpx.ByteStream(body))

    services.router.transport = httpx.MockTransport(upstream)
    r = client.post("/router/v1/chat/completions", json={"model": "qwen3.8-27b", "messages": [{"role": "user", "content": "prueba"}]})
    assert r.status_code == 200, r.text
    assert r.json() == {"echo": "qwen-local"}
    assert r.headers["x-prometheus-replica"] == "extra-pc-prueba" and r.headers["x-prometheus-skipped"] == "qwen38-27b-1m"
    assert len(seen) == 2 and seen[1] == "http://pc.test:8080/v1/chat/completions"
    status = call("router_status")
    assert status["stats"]["qwen38-27b-1m"]["failed"] == 1 and status["decisions"][0]["to"] == "extra-pc-prueba"
    down = next(c for c in call("router_pick", {"model": "qwen3.8-27b"})["candidates"] if c["key"] == "qwen38-27b-1m")
    assert not down["up"] and "no responde" in down["why"]
    models = client.get("/router/v1/models").json()
    assert {"qwen3.8-27b"} <= {m["id"] for m in models["data"]}
    assert client.post("/router/v1/chat/completions", json={"model": "nothing"}).status_code == 404


def test_extra_replicas_are_validated(call):
    bad = call("settings_set", {"router_extra": [{"name": "x", "base_url": "nope", "models": ["m"]}]}, status=400)
    assert "base_url" in json.dumps(bad)
    call("settings_set", {"router_advertise": "sometimes"}, status=400)
