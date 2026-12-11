"""The family and the serving panel must see the same offer, even during startup."""


def test_preference_and_first_chat_are_distinct(call, client, world):
    assert call("endpoints")["chat"] == {"preferred": "", "status": "automatic", "first": None}
    world.serving["qwen38-27b-1m"] = {"spark3"}
    call("settings_set", {"default_endpoint": "glm53-tp3"})
    result = call("endpoints")
    assert result["chat"] == {"preferred": "glm53-tp3", "status": "unavailable", "first": "qwen38-27b-1m"}
    assert not result["endpoints"][0]["default"]
    world.serving["glm53-tp3"] = {"spark1", "spark2", "spark3"}
    call("settings_set", {"default_endpoint": "qwen38-27b-1m"})
    result = call("endpoints")
    assert result["chat"] == {"preferred": "qwen38-27b-1m", "status": "available", "first": "qwen38-27b-1m"}
    assert result["endpoints"][0]["default"]
    public = client.get("/api/endpoints").json()
    assert public.pop("nodes") and public == result
    call("settings_set", {"default_endpoint": "gone"})
    assert call("endpoints")["chat"]["status"] == "missing"


def test_auxiliary_recipes_remain_visible_but_never_lead_chat(call, services, world, monkeypatch):
    recipes = services.recipes.list()
    recipes[0]["kind"] = "embedding"
    monkeypatch.setattr(services.recipes, "list", lambda: recipes)
    world.serving["glm53-tp3"] = {"spark1", "spark2", "spark3"}
    call("settings_set", {"default_endpoint": "glm53-tp3"})
    result = call("endpoints")
    assert result["chat"] == {"preferred": "glm53-tp3", "status": "non_chat", "first": None}
    assert result["endpoints"][0]["kind"] == "embedding" and not result["endpoints"][0]["default"]
    world.serving["qwen38-27b-1m"] = {"spark3"}
    result = call("endpoints")
    assert result["chat"]["first"] == result["endpoints"][0]["recipe"] == "qwen38-27b-1m"
    assert len(result["endpoints"]) == 2


def test_stored_running_cannot_override_pending_ownership(call, services, world, monkeypatch):
    name = "glm53-tp3"
    call("settings_set", {"default_endpoint": name})
    recipes = services.recipes
    recipes.state[name] = {"state": "running"}
    world.serving[name] = {"spark1", "spark2", "spark3"}
    rows = recipes.list()
    rows[0]["scripts"]["health"] = "health.sh"
    monkeypatch.setattr(recipes, "list", lambda: rows)
    monkeypatch.setattr(recipes, "_refresh_owned", lambda *args: None)
    assert recipes.endpoints() == []
    assert call("endpoints")["chat"]["status"] == "verifying"
    recipes.state[name] = {"state": "stopped"}
    services.cluster.node("spark1").metrics["servers"] = [{"engine": "vllm", "port": rows[0]["port"]}]
    assert call("endpoints")["endpoints"] == []
    # Discovery still protects this port against conflicting deployments.
    assert recipes.detected()[0]["port"] == rows[0]["port"]


def test_failed_lookup_does_not_republish_cached_result(call, services, world, monkeypatch):
    name = "glm53-tp3"
    world.serving[name] = {"spark1", "spark2", "spark3"}
    assert call("endpoints")["endpoints"]
    monkeypatch.setattr(services.recipes, "owned", lambda *a, **kw: {"up": False, "error": "unknown head"})
    assert call("endpoints")["endpoints"] == []
