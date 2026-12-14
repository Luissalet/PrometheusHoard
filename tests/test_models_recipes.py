import time

import pytest


def test_inventory(call):
    inv = call("models_list", {})["nodes"]
    assert [m["name"] for m in inv["spark1"]] == ["glm-5.3-flash-nvfp4"]
    m = inv["spark1"][0]
    assert m["max_context"] == 1048576 and m["quant"] == "modelopt" and m["repo"] == "demo/glm-5.3-flash-nvfp4"


def test_download_job(call, services):
    job = call("model_download", {"node": "spark2", "repo": "https://huggingface.co/demo/tiny-model"})
    assert job["kind"] == "download" and job["meta"]["target"] == "~/models/tiny-model"
    assert call("model_download", {"node": "spark2", "repo": "demo/tiny-model"}, status=409)["code"] == "busy"
    time.sleep(0.4)
    done = call("job_get", {"job": job["id"]})
    assert done["state"] == "done" and done["progress"] == 1.0
    names = [m["name"] for m in call("models_list", {"node": "spark2", "refresh": True})["nodes"]["spark2"]]
    assert "tiny-model" in names


def test_bad_repo(call):
    assert call("model_download", {"node": "spark2", "repo": "no slash"}, status=400)["code"] == "invalid"


def test_copy_uses_the_fabric(call, world):
    jobs = call("model_copy", {"node": "spark1", "model": "glm-5.3-flash-nvfp4", "to": ["spark2", "spark3"]})["jobs"]
    assert [j["meta"]["via"] for j in jobs] == ["cx7", "cx7"]
    cmds = [c for n, c in world.commands if "rsync" in c] or [j for j in jobs]
    assert jobs[0]["meta"]["host"].startswith("10.100.")


def test_copy_destination_is_literal_parent_with_native_home_adaptation(call, world, services):
    import shlex

    services.cluster.node("spark1").metrics["home"] = "/home/origin"
    services.cluster.node("spark2").metrics["home"] = "/home/target"
    source = "/home/origin/models/fixture"
    destination = "/home/origin/Ensayo 'ñ, #1"
    args = {"node": "spark1", "model": source, "to": ["spark2"], "dest": destination}
    job = call("model_copy", args)["jobs"][0]
    command = world.jobs[job["id"]]["cmd"]
    parts = shlex.split(command)
    adapted = "/home/target/Ensayo 'ñ, #1"
    split_at = parts.index("&&")
    assert parts[split_at - 3:split_at] == ["mkdir", "-p", adapted]
    assert parts[-2] == source and parts[-1].endswith(":" + adapted + "/")
    assert job["meta"]["src"] == "spark1" and job["meta"]["dst"] == "spark2"
    assert "dest" not in job["meta"]  # the UI must not invent persisted destination history
    assert args["dest"] == destination
    default = call("model_copy", {"node": "spark1", "model": source, "to": ["spark2"]})["jobs"][0]
    default_parts = shlex.split(world.jobs[default["id"]]["cmd"])
    split_default = default_parts.index("&&")
    assert default_parts[split_default - 3:split_default] == ["mkdir", "-p", "/home/target/models"]


def test_model_delete_confirm(call):
    assert call("model_delete", {"node": "spark3", "model": "qwen3.8-27b-nvfp4"}, status=400)["code"] == "confirm_required"
    call("model_delete", {"node": "spark3", "model": "qwen3.8-27b-nvfp4", "confirm": True})
    assert call("models_list", {"node": "spark3", "refresh": True})["nodes"]["spark3"] == []


def test_recipes_and_deploy_cycle(call):
    names = [r["name"] for r in call("recipes_list")["recipes"]]
    assert names == ["glm53-tp3", "qwen38-27b-1m"]
    d = call("deploy_start", {"recipe": "qwen38-27b-1m", "wait": True})
    assert d["state"] == "running" and d["served"] == ["qwen3.8-27b"]
    eps = call("endpoints")["endpoints"]
    assert eps[0]["base_url"].endswith(":8001/v1") and eps[0]["max_model_len"] == 1048576
    conflict = call("deploy_start", {"recipe": "glm53-tp3"}, status=409)
    assert conflict["conflicts"] == ["qwen38-27b-1m"]
    d = call("deploy_start", {"recipe": "glm53-tp3", "stop_conflicts": True, "wait": True})
    assert d["state"] == "running"
    states = {x["recipe"]: x["state"] for x in call("deployments")["deployments"]}
    assert states == {"glm53-tp3": "running", "qwen38-27b-1m": "stopped"}
    ov = call("sparks_overview")
    assert ov["nodes"][2]["deployments"][0]["role"] == "worker"
    call("deploy_stop", {"recipe": "glm53-tp3"})
    assert call("endpoints")["endpoints"] == []


def test_recipe_env_and_order(call, world):
    call("deploy_start", {"recipe": "glm53-tp3", "wait": True})
    starts = sorted((j["start"], j["node"]) for j in world.jobs.values() if "start.sh" in j["cmd"])
    assert [n for _, n in starts] == ["spark1", "spark2", "spark3"]  # head first
    job = next(j for j in world.jobs.values() if "start.sh" in j["cmd"] and j["node"] == "spark2")
    env = job["env"]
    assert env["PROM_ROLE"] == "worker" and env["PROM_HEAD"] == "spark1" and env["PROM_HEAD_IP"] == "10.100.36.1"
    assert env["SPARK_NODE"] == "spark2"  # the recipe's own reference, passed through
    call("deploy_stop", {"recipe": "glm53-tp3"})


def test_recipe_write_and_foreign_schema(call, services):
    definition = {"nodes": ["Spark1", "Spark2"], "head_node": "Spark1", "port": 8010, "served_model_name": "x", "start_timeout": 30,
                  "endpoint": "http://192.168.0.236:8010/v1", "scripts": {"start": "start.sh", "stop": "stop.sh", "health": "health.sh"}}
    r = call("recipe_write", {"recipe": "foreign", "definition": definition, "scripts": {"start.sh": "echo a\r\n", "stop.sh": "echo b", "health.sh": "echo {}"}})
    assert r["nodes"] == ["spark1", "spark2"] and r["head"] == "spark1" and r["ready_timeout_s"] == 30
    assert r["scripts"]["health"] == "health.sh"
    dep = next(d for d in call("deployments")["deployments"] if d["recipe"] == "foreign")
    assert dep["base_url"] == "http://192.168.0.236:8010/v1"
    assert (services.recipes.folder / "foreign" / "start.sh").read_bytes() == b"echo a\n"
    assert call("recipe_write", {"recipe": "foreign", "definition": definition, "scripts": {"start.sh": "", "stop.sh": ""}}, status=409)


def test_job_history_filters_before_limit_without_writing_recorded_jobs(call, services):
    records = [{"id": "old-failed", "node": "spark1", "kind": "copy", "title": "Older failed fixture", "state": "failed", "rc": 7,
                "created": 100.0, "finished": 110.0, "log": "old fixture log"}]
    records += [{"id": f"new-{i}", "node": "spark2", "kind": "copy", "title": f"New fixture {i}", "state": "done", "rc": 0,
                 "created": 200.0 + i, "finished": 300.0 + i, "log": "done fixture"} for i in range(59)]
    services.jobs.jobs = {job["id"]: job for job in records}
    services.jobs._save()
    before = services.jobs.path.read_bytes()
    assert "old-failed" not in {job["id"] for job in call("jobs_list", {"limit": 50})["jobs"]}
    selected = call("jobs_list", {"node": "spark1", "state": "failed", "limit": 50})["jobs"]
    assert [(job["id"], job["node"], job["state"], job["rc"], job["log"]) for job in selected] == [("old-failed", "spark1", "failed", 7, "old fixture log")]
    assert call("jobs_list", {"node": "spark2", "state": "failed", "limit": 50})["jobs"] == []
    assert services.jobs.path.read_bytes() == before


def test_start_refuses_offline_node(call, world, services):
    world.power["spark3"] = "off"
    services.cluster.probe_all()
    assert call("deploy_start", {"recipe": "qwen38-27b-1m"}, status=503)["code"] == "unreachable"


def test_logs_and_jobs(call):
    call("deploy_start", {"recipe": "qwen38-27b-1m", "wait": True})
    logs = call("deploy_logs", {"recipe": "qwen38-27b-1m"})
    assert logs["node"] == "spark3" and logs["jobs"][0]["state"] == "done"
    jobs = call("jobs_list", {"state": "done"})["jobs"]
    assert any(j["kind"] == "recipe" for j in jobs)
    call("deploy_stop", {"recipe": "qwen38-27b-1m"})


def test_job_cancel(call, world):
    world.job_s = 30
    job = call("model_download", {"node": "spark1", "repo": "demo/slow"})
    out = call("job_cancel", {"job": job["id"]})
    assert out["state"] == "cancelled"


def test_files_transfer(call):
    jobs = call("files_transfer", {"src_node": "spark1", "paths": ["~/Documentos"], "dst_nodes": ["spark3"]})["jobs"]
    assert jobs[0]["kind"] == "copy" and jobs[0]["meta"]["via"] == "cx7"


def test_servers_started_outside_a_recipe_are_offered(call, services, world, monkeypatch):
    node = services.cluster.node("spark2")
    node.metrics["servers"] = [{"engine": "vllm", "model": "/model", "port": 8003, "served_name": "manual", "max_len": 4096, "tp": None, "pid": 7}]
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "manual"}]}) if ":8003/" in url else (0, "refused"))
    eps = call("endpoints")["endpoints"]
    assert eps == [{"recipe": "spark2-8003", "title": "manual (Spark2:8003)", "base_url": "http://spark-spark2.local:8003/v1", "models": ["manual"],
                    "max_model_len": 4096, "nodes": ["spark2"], "head": "spark2", "engine": "vllm", "default": False, "detected": True,
                    "kind": "chat"}]
    ov = call("sparks_overview")
    assert ov["detected"][0]["up"] and ov["nodes"][1]["deployments"][0]["detected"]


def test_a_shared_port_is_not_taken_for_the_wrong_recipe(call, services, monkeypatch):
    # a server answers on the qwen recipe's port but serves another model or another context
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "otro", "max_model_len": 4096}]}) if ":8001/" in url else (0, "x"))
    dep = next(d for d in call("deployments")["deployments"] if d["recipe"] == "qwen38-27b-1m")
    assert dep["state"] == "stopped" and "another server" in dep["health"]["error"]
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "qwen3.8-27b", "max_model_len": 262144}]}) if ":8001/" in url else (0, "x"))
    dep = next(d for d in call("deployments")["deployments"] if d["recipe"] == "qwen38-27b-1m")
    assert dep["state"] == "stopped" and "context" in dep["health"]["error"]


def test_a_failed_stop_is_reported(call, services, world):
    call("deploy_start", {"recipe": "qwen38-27b-1m", "wait": True})
    folder = services.recipes.folder / "qwen38-27b-1m"
    (folder / "stop.sh").write_text("exit 3\n")
    out = call("deploy_stop", {"recipe": "qwen38-27b-1m"})
    assert out["state"] == "failed" and "stop.sh" in out["message"]


def test_health_script_gates_readiness(call, services, world, monkeypatch):
    folder = services.recipes.folder / "qwen38-27b-1m"
    (folder / "health.sh").write_text("echo '{\"ready\": false, \"state\": \"starting\"}'\n")
    r = services.recipes.load("qwen38-27b-1m")
    assert r["scripts"]["health"] == "health.sh"
    world.serving["qwen38-27b-1m"] = {"spark3"}
    monkeypatch.setattr(services.cluster.node("spark3").transport, "run",
                        lambda cmd, timeout=30.0, stdin=None: __import__("prometheus_hoard.transport", fromlist=["RunResult"]).RunResult(0, '{"ready": false, "state": "starting"}\n', ""))
    res = services.recipes.ready(r)
    assert res["up"] is False and "not ready" in res["error"]


def _with_health_script(call, services, name="hs"):
    definition = {"nodes": ["spark1"], "head": "spark1", "port": 8020, "served_model_name": "hs-model",
                  "scripts": {"start": "start.sh", "stop": "stop.sh", "health": "health.sh"}}
    call("recipe_write", {"recipe": name, "definition": definition, "scripts": {"start.sh": "echo a", "stop.sh": "echo b", "health.sh": "echo {}"}})
    return services.recipes.load(name)


@pytest.mark.parametrize("rc,out,up", [
    (1, '{"ready": true}', False),                 # non-zero exit is never ready
    (0, '{"ok": false, "ready": true}', False),    # ok:false wins
    (0, '{"ready": false, "state": "loading"}', False),
    (0, "no json at all", False),
    (0, '{"ok": true, "ready": true}', True),
])
def test_health_script_is_fail_closed(call, services, monkeypatch, rc, out, up):
    from prometheus_hoard.transport import RunResult

    r = _with_health_script(call, services)
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "hs-model"}]}) if ":8020/" in url else (0, "x"))
    node = services.cluster.node("spark1")
    orig = node.transport.run
    monkeypatch.setattr(node.transport, "run", lambda cmd, **kw: RunResult(rc, out, "") if "health.sh" in cmd else orig(cmd, **kw))
    assert services.recipes.ready(r)["up"] is up
    services.recipes._owned_cache.clear()
    first = next(d for d in call("deployments")["deployments"] if d["recipe"] == "hs")
    assert first["state"] == "stopped"            # the panel does not wait for health.sh: verifying, the stored state stays
    for _ in range(50):
        if "hs" in services.recipes._owned_cache:
            break
        time.sleep(0.05)
    dep = next(d for d in call("deployments")["deployments"] if d["recipe"] == "hs")
    assert (dep["state"] == "running") is up


def test_an_empty_model_list_is_not_the_recipe(call, services, monkeypatch):
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": []}) if ":8001/" in url else (0, "x"))
    dep = next(d for d in call("deployments")["deployments"] if d["recipe"] == "qwen38-27b-1m")
    assert dep["state"] == "stopped" and "lists no model" in dep["health"]["error"]


@pytest.mark.parametrize("state", ["failed", "stopping", "starting"])
def test_unsettled_recipes_keep_their_sparks(call, services, state):
    services.recipes._set("qwen38-27b-1m", state=state, nodes=["spark3"])
    assert "qwen38-27b-1m" in services.recipes.busy_nodes().get("spark3", [])
    out = call("deploy_start", {"recipe": "glm53-tp3"}, status=409)
    assert out["conflicts"] == ["qwen38-27b-1m"]


def test_a_server_outside_any_recipe_blocks_the_start(call, services, monkeypatch):
    node = services.cluster.node("spark2")
    node.metrics["servers"] = [{"engine": "vllm", "model": "/m", "port": 8003, "served_name": "manual", "max_len": 4096, "tp": None, "pid": 7}]
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "manual"}]}) if ":8003/" in url else (0, "refused"))
    out = call("deploy_start", {"recipe": "glm53-tp3", "stop_conflicts": True}, status=409)
    assert out["conflicts"] == ["spark2-8003"] and "outside any recipe" in out["error"]


def test_a_second_stop_is_refused_while_the_first_runs(call, services, world):
    call("deploy_start", {"recipe": "qwen38-27b-1m", "wait": True})
    world.job_s = 2.0
    services.recipes.stop("qwen38-27b-1m", wait=False)
    out = call("deploy_stop", {"recipe": "qwen38-27b-1m"}, status=409)
    assert out["code"] == "busy"
    for _ in range(100):
        if services.recipes.state["qwen38-27b-1m"]["state"] == "stopped":
            break
        time.sleep(0.1)
    assert services.recipes.state["qwen38-27b-1m"]["state"] == "stopped"
    assert "qwen38-27b-1m" not in services.recipes._stopping


def test_a_multi_node_server_started_by_hand_holds_its_worker_sparks(call, services, monkeypatch):
    head, w2, w3 = (services.cluster.node(n) for n in ("spark1", "spark2", "spark3"))
    head.metrics["servers"] = [{"engine": "vllm", "model": "/m", "port": 8002, "served_name": "glm", "max_len": 1048576, "tp": 2, "pid": 7}]
    head.metrics["containers"] = [{"name": "glm53"}, {"name": "mentatd"}]
    head.metrics["gpu"]["apps"] = [{"pid": 8, "name": "VLLM::Worker_TP0", "mem_mb": 89000}]
    w3.metrics["containers"] = [{"name": "glm53"}, {"name": "mentatd"}]
    w3.metrics["gpu"]["apps"] = [{"pid": 9, "name": "VLLM::Worker_TP1", "mem_mb": 89000}]
    w2.metrics["containers"] = [{"name": "mentatd"}]
    w2.metrics["gpu"]["apps"] = [{"pid": 10, "name": "python3", "mem_mb": 1000}]   # not a worker
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "glm"}]}) if ":8002/" in url else (0, "refused"))
    ep = call("endpoints")["endpoints"][0]
    assert ep["recipe"] == "spark1-8002" and ep["nodes"] == ["spark1", "spark3"]
    ov = call("sparks_overview")
    assert ov["nodes"][2]["deployments"][0]["role"] == "worker" and ov["nodes"][1]["deployments"] == []
    assert services.recipes.busy_nodes()["spark3"] == ["spark1-8002"]
    assert call("deploy_start", {"recipe": "qwen38-27b-1m"}, status=409)["conflicts"] == ["spark1-8002"]


def test_a_start_is_refused_while_a_stop_registers(call, services):
    services.recipes._stopping.add("qwen38-27b-1m")
    assert call("deploy_start", {"recipe": "qwen38-27b-1m"}, status=409)["code"] == "busy"
    services.recipes._stopping.discard("qwen38-27b-1m")


def test_a_stop_never_confirms_while_the_start_is_still_inside_a_step(call, services):
    import threading

    hold = threading.Event()
    stuck = threading.Thread(target=hold.wait, name="start-qwen38-27b-1m", daemon=True)
    stuck.start()
    services.recipes._threads["qwen38-27b-1m"] = stuck
    services.recipes._set("qwen38-27b-1m", state="starting", nodes=["spark3"])
    services.recipes.cancel_wait_s = 0.2
    assert call("deploy_stop", {"recipe": "qwen38-27b-1m"}, status=409)["code"] == "busy"
    assert services.recipes.state["qwen38-27b-1m"]["state"] == "starting"      # not called stopped
    assert "qwen38-27b-1m" in services.recipes._cancel                          # the start still has to leave
    assert "qwen38-27b-1m" not in services.recipes._stopping                    # and the stop can be repeated
    hold.set()
    stuck.join()
    out = call("deploy_stop", {"recipe": "qwen38-27b-1m"})
    assert out["state"] == "stopped"


def test_the_panel_never_waits_for_a_slow_health_script(call, services, monkeypatch):
    from prometheus_hoard.transport import RunResult

    _with_health_script(call, services, "slow")
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "hs-model"}]}) if ":8020/" in url else (0, "x"))
    node = services.cluster.node("spark1")
    orig = node.transport.run

    def slow(cmd, **kw):
        if "health.sh" in cmd:
            time.sleep(1.5)
            return RunResult(0, '{"ok": true, "ready": true}', "")
        return orig(cmd, **kw)

    monkeypatch.setattr(node.transport, "run", slow)
    t0 = time.time()
    call("deployments")
    assert time.time() - t0 < 1.0
    for _ in range(60):
        if "slow" in services.recipes._owned_cache:
            break
        time.sleep(0.05)
    dep = next(d for d in call("deployments")["deployments"] if d["recipe"] == "slow")
    assert dep["state"] == "running" and dep["external"]


def test_a_coexisting_server_shares_the_sparks_of_the_main_model(call, services):
    definition = {"nodes": ["spark2"], "port": 8095, "served_model_name": "thx-01", "kind": "decision", "coexist": True,
                  "memory_gb": 2, "health_path": "/v1/models"}
    r = call("recipe_write", {"recipe": "decider", "definition": definition, "scripts": {"start.sh": "echo a", "stop.sh": "echo b"}})
    assert r["coexist"] is True and r["kind"] == "decision"
    assert call("deploy_start", {"recipe": "glm53-tp3", "wait": True})["state"] == "running"
    assert call("deploy_start", {"recipe": "decider", "wait": True})["state"] == "running"   # no conflict with the main model
    eps = {e["recipe"]: e for e in call("endpoints")["endpoints"]}
    assert eps["decider"]["kind"] == "decision" and eps["glm53-tp3"]["kind"] == "chat"
    assert eps["decider"]["default"] is False
    # Another main model replaces GLM but never counts the coexisting server as a conflict.
    out = call("deploy_start", {"recipe": "qwen38-27b-1m"}, status=409)
    assert out["conflicts"] == ["glm53-tp3"]
    call("deploy_stop", {"recipe": "glm53-tp3"})
    states = {x["recipe"]: x["state"] for x in call("deployments")["deployments"]}
    assert states["decider"] == "running" and states["glm53-tp3"] == "stopped"
    # Two coexisting servers on the same node and port do clash.
    call("recipe_write", {"recipe": "decider-b", "definition": {**definition, "served_model_name": "laya"},
                          "scripts": {"start.sh": "echo a", "stop.sh": "echo b"}})
    assert call("deploy_start", {"recipe": "decider-b"}, status=409)["conflicts"] == ["decider"]
    call("deploy_stop", {"recipe": "decider"})


def test_an_engine_behind_the_recipe_proxy_belongs_to_the_recipe(call, services, monkeypatch):
    definition = {"nodes": ["spark2"], "port": 8031, "extra_ports": [8030, "8030", 8031], "served_model_name": "",
                  "health_path": "/health"}
    r = call("recipe_write", {"recipe": "proxied", "definition": definition, "scripts": {"start.sh": "echo a", "stop.sh": "echo b"}})
    assert r["extra_ports"] == [8030]   # deduplicated, the main port left out
    node = services.cluster.node("spark2")
    node.metrics["servers"] = [{"engine": "sglang", "model": "/m", "port": 8030, "served_name": "engine", "max_len": 4096, "tp": None, "pid": 9}]
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "engine"}]}) if ":8030/" in url else (0, "refused"))
    # Stopped, the engine left behind is still a server outside any recipe.
    assert call("deploy_start", {"recipe": "glm53-tp3", "stop_conflicts": True}, status=409)["conflicts"] == ["spark2-8030"]
    services.recipes._set("proxied", state="running", nodes=["spark2"])
    assert not [e for e in call("endpoints")["endpoints"] if e["detected"]]
    out = call("deploy_start", {"recipe": "glm53-tp3"}, status=409)
    assert out["conflicts"] == ["proxied"] and "outside any recipe" not in out["error"]


@pytest.mark.parametrize("bad", ["30000", [0], ["x"], [70000]])
def test_extra_ports_are_checked(call, services, bad):
    out = call("recipe_write", {"recipe": "badports", "definition": {"nodes": ["spark1"], "port": 8040, "extra_ports": bad},
                                "scripts": {"start.sh": "echo a", "stop.sh": "echo b"}}, status=400)
    assert "extra_ports" in out["error"]


def test_a_twin_recipe_on_the_same_address_is_not_running_and_can_take_over(call, services, monkeypatch):
    """Two checkpoints of one model: same Sparks, port and served name. Only the one that was loaded is running, and loading the
    other one replaces it instead of answering that it was already running."""
    definition = {"nodes": ["spark1"], "port": 8888, "served_model_name": "twin-model", "memory_gb": 2, "health_path": "/v1/models"}
    scripts = {"start.sh": "echo a", "stop.sh": "echo b"}
    call("recipe_write", {"recipe": "twin-new", "definition": {**definition, "title": "Twin new"}, "scripts": scripts})
    call("recipe_write", {"recipe": "twin-old", "definition": {**definition, "title": "Twin old"}, "scripts": scripts})
    monkeypatch.setattr(services.recipes, "http", lambda url, timeout=2.0: (200, {"data": [{"id": "twin-model"}]}) if ":8888/" in url else (0, "x"))
    services.recipes._set("twin-new", state="running", nodes=["spark1"], external=False)
    states = {d["recipe"]: d for d in call("deployments")["deployments"]}
    assert states["twin-new"]["state"] == "running"
    assert states["twin-old"]["state"] == "stopped" and not states["twin-old"]["health"]["up"]
    assert [e["recipe"] for e in call("endpoints")["endpoints"] if e["recipe"].startswith(("twin", "router"))] == ["twin-new"]
    # Loading the twin is a real load with a conflict to unload, never "it was already running".
    assert call("deploy_start", {"recipe": "twin-old"}, status=409)["conflicts"] == ["twin-new"]

