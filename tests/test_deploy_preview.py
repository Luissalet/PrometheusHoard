"""Deployment previews use the launch rules without creating jobs or changing the cluster."""
from copy import deepcopy


MAIN = "glm53-tp3"
SMALL = "qwen38-27b-1m"


def test_preview_is_read_only_and_marks_the_preferred_chat(call, services, world):
    world.serving[SMALL] = {"spark3"}
    call("settings_set", {"default_endpoint": SMALL})
    before = deepcopy((world.jobs, world.serving, services.recipes.state))
    result = call("deploy_preview", {"recipe": MAIN})
    assert result["status"] == "conflict" and result["preferred_conflict"] == SMALL
    assert result["conflicts"] == [SMALL] and not result["external_conflicts"]
    assert [n["conflicts"] for n in result["nodes"]] == [[], [], [SMALL]]
    assert result["nodes"][0]["role"] == "head"
    assert result["uri"] == "hoard://prometheus/recipe/" + MAIN
    assert call("deploy_preview", {"recipe": SMALL})["status"] == "running"
    assert before == (world.jobs, world.serving, services.recipes.state)
    conflict = call("deploy_start", {"recipe": MAIN}, status=409)
    assert conflict["conflicts"] == result["conflicts"] and conflict["preferred_conflict"] == SMALL


def test_preview_distinguishes_zero_unknown_and_unreachable(call, services):
    node = services.cluster.node("spark3")
    args = {"recipe": SMALL}
    node.metrics["memory"]["available"] = 60_000_000_000
    assert call("deploy_preview", args)["status"] == "ready"
    node.metrics["memory"]["available"] = 0
    short = call("deploy_preview", args)
    assert short["status"] == "short" and short["nodes"][0]["shortfall_bytes"] == 60_000_000_000
    assert call("deploy_start", args, status=409)["code"] == "conflict"
    node.metrics["memory"]["available"] = None
    assert call("deploy_preview", args)["status"] == "unknown"
    node.error = "offline"
    assert call("deploy_preview", args)["status"] == "offline"
    call("deploy_preview", {"recipe": "missing"}, status=404)


def test_preview_matches_external_conflicts_and_never_promises_to_stop_them(call, services, world):
    services.cluster.node("spark2").metrics["servers"] = [{"engine": "vllm", "port": 8003}]
    args = {"recipe": MAIN}
    preview = call("deploy_preview", args)
    assert preview["external_conflicts"] == ["spark2-8003"]
    error = call("deploy_start", {**args, "stop_conflicts": True}, status=409)
    assert error["external_conflicts"] == preview["external_conflicts"] and not world.jobs


def test_confirmation_does_not_unload_an_unexpected_model(call, world):
    world.serving[SMALL] = {"spark3"}
    for names in ([], ["previous"]):
        result = call("deploy_start", {"recipe": MAIN, "stop_conflicts": True, "expected_conflicts": names}, status=409)
        assert result["code"] == "conflict" and result["conflicts"] == [SMALL]
        assert not world.jobs and world.serving[SMALL] == {"spark3"}


def test_confirmed_list_still_allows_the_requested_switch(call):
    call("deploy_start", {"recipe": SMALL, "wait": True})
    preview = call("deploy_preview", {"recipe": MAIN})
    started = call("deploy_start", {"recipe": MAIN, "stop_conflicts": True,
                                   "expected_conflicts": preview["conflicts"], "wait": True})
    assert started["state"] == "running"


def test_preview_honours_coexistence_and_reports_missing_nodes(call, services, world):
    world.serving[MAIN] = {"spark1", "spark2", "spark3"}
    for name, node in (("side", "spark1"), ("other", "spark1"), ("absent", "missing")):
        call("recipe_write", {"recipe": name, "definition": {"nodes": [node], "coexist": True, "port": 8033,
                              "served_model_name": name, "memory_gb": 1}, "scripts": {"start.sh": "true", "stop.sh": "true"}})
    assert call("deploy_preview", {"recipe": "side"})["status"] == "ready"
    world.serving["side"] = {"spark1"}
    assert call("deploy_preview", {"recipe": "other"})["conflicts"] == ["side"]
    absent = call("deploy_preview", {"recipe": "absent"})
    assert absent["status"] == "offline" and absent["nodes"][0]["missing"]
