"""The workshop: opening and closing against the invented cluster, coming back by itself, and the heavy work queue."""

import io
import json
import os
import subprocess
import sys
import time

import pytest

from prometheus_hoard.errors import SparkError
from prometheus_hoard.workshop.core import clean_returns, progress_of
from prometheus_hoard.workshop.kinds import Kinds
from prometheus_hoard.workshop.tasks import LATE_S, said_in


@pytest.fixture
def loaded(services, world):
    """The three invented Sparks serving the big model."""
    world.job_s = 0.05
    services.recipes.start("glm53-tp3", wait=True)
    services.cluster.probe_all()
    assert services.recipes.get("glm53-tp3")["state"] == "running"
    return services


def modes(s):
    return {x["id"]: x["mode"] for x in s.workshop.status()["sparks"]}


def finish(s, timeout=20):
    op = s.workshop.wait(timeout)
    assert op["state"] != "running", op
    s.cluster.probe_all()
    return op


def kind(tmp_path, **needs):
    """A kind of work of its own, as a new folder would add it."""
    folder = tmp_path / "kinds" / "eco"
    folder.mkdir(parents=True)
    (folder / "kind.json").write_text('{"name": {"es": "Eco", "en": "Echo"}, "inputs": {"min": 0, "max": 2, "accept": [".txt"]}, "needs": %s, '
                                      '"params": [{"id": "words", "name": {"es": "Palabras", "en": "Words"}, "type": "int", "min": 1, "max": 9, "default": 3},'
                                      ' {"id": "tone", "name": {"es": "Tono", "en": "Tone"}, "type": "choice", "choices": [{"value": "a"}, {"value": "b"}], "default": "a"}]}'
                                      % __import__("json").dumps({"memory_gb": 1, **needs}), encoding="utf-8")
    (folder / "run.py").write_text("print('eco')\n", encoding="utf-8")
    return Kinds(tmp_path / "kinds")


def test_status_says_what_is_measured(loaded, call):
    st = call("workshop_status")
    assert st["mode"] == "model" and {x["mode"] for x in st["sparks"]} == {"model"}
    assert st["model"]["recipe"] == "glm53-tp3" and st["model"]["uses"]["running"] is not None
    assert all(x["model"]["recipe"] == "glm53-tp3" for x in st["sparks"])
    loaded.recipes.stop("glm53-tp3")
    loaded.cluster.probe_all()
    assert set(modes(loaded).values()) == {"free"}            # no model and nobody opened a workshop: it does not claim one


def test_plan_tells_who_uses_the_model_and_changes_nothing(loaded, call, world):
    before = len(world.jobs)
    plan = call("workshop_plan", {"action": "open", "nodes": ["spark1"]})
    unload = plan["unloads"][0]
    assert unload["recipe"] == "glm53-tp3" and unload["also"] == ["spark2", "spark3"]
    assert any("Spark2, Spark3" in w["es"] for w in plan["warnings"])
    assert unload["uses"]["who"] and unload["uses"]["who"][0]["name"]
    assert [s["id"] for s in plan["steps"]] == ["unload", "prepare", "bell"] and plan["seconds"] > 0
    assert plan["rest_choices"] == [] or all("spark1" not in r["nodes"] for r in plan["rest_choices"])
    assert len(world.jobs) == before and modes(loaded)["spark1"] == "model"


def test_what_stops_is_read_from_a_machine_nobody_opened_from_here(loaded, call, world):
    w = loaded.workshop
    w.look()
    for n in w.seen.values():                                    # the page was open a while ago; since then somebody works there by hand
        n["read"] -= 60
    world.workshop["spark2"]["uses"] = [{"kind": "copy", "name": "hub-ana", "processes": 3, "cpu": 180.0, "rss": 10**9, "gpu_mb": 0, "ports": [], "started": time.time(), "commands": ["pytest"]}]
    plan = call("workshop_plan", {"action": "close", "recipe": "glm53-tp3"})
    assert [(x["node"], [d["name"] for d in x["working"]]) for x in plan["stops"]] == [("spark2", ["hub-ana"])] and plan["grace_s"] == 120


def test_open_unloads_prepares_and_leaves_the_doorbell(loaded, call, world):
    call("workshop_open", {"expected": ["glm53-tp3"], "by": "test"})
    op = finish(loaded)
    assert op["state"] == "done", op
    assert [s["state"] for s in op["steps"]] == ["done", "done", "done"]
    st = loaded.workshop.status()
    assert {x["mode"] for x in st["sparks"]} == {"workshop"} and st["mode"] == "workshop"
    assert all(x["ready"]["current"] for x in st["sparks"])
    bell = world.workshop["spark1"]["bell"]
    assert bell["up"] and bell["port"] == 8000 and "taller" in bell["message"]["text"]
    assert st["model"]["recipe"] == "glm53-tp3" and st["model"]["load_s"] is None       # nobody has measured it nor written it: it is not invented


def test_open_stops_when_what_is_loaded_changed(loaded, call):
    r = call("workshop_open", {"expected": ["qwen38-27b-1m"]}, status=409)
    assert r["changed"] and modes(loaded)["spark1"] == "model"


def test_part_of_the_sparks_with_another_recipe_on_the_rest(loaded, call):
    r = call("workshop_open", {"nodes": ["spark1", "spark3"], "rest": "qwen38-27b-1m"}, status=409)
    assert "spark3" in r["error"]
    call("workshop_open", {"nodes": ["spark1", "spark2"], "rest": "qwen38-27b-1m"})
    assert finish(loaded)["state"] == "done"
    assert modes(loaded) == {"spark1": "workshop", "spark2": "workshop", "spark3": "model"}


def test_what_was_put_on_the_other_sparks_leaves_when_the_model_comes_back(loaded, call):
    call("workshop_open", {"nodes": ["spark1", "spark2"], "rest": "qwen38-27b-1m"})
    assert finish(loaded)["state"] == "done"
    plan = call("workshop_plan", {"action": "close"})
    assert plan["recipe"] == "glm53-tp3" and [u["recipe"] for u in plan["unloads"]] == ["qwen38-27b-1m"] and plan["also"] == []
    call("workshop_close", {"grace_s": 0})
    op = finish(loaded, 40)
    assert op["state"] == "done", op
    assert loaded.recipes.get("glm53-tp3")["state"] == "running" and loaded.recipes.get("qwen38-27b-1m")["state"] == "stopped"


@pytest.fixture
def two(services, world):
    """Two models, each on its Spark, and one Spark free."""
    world.job_s = 0.05
    raw = {"title": "Pequeño", "nodes": ["spark1"], "port": 8002, "served_model_name": "peque", "model": "/models/peque", "ready_timeout_s": 60}
    services.recipes.write_recipe("peque", raw, {"start.sh": "#!/bin/bash\necho start\n", "stop.sh": "#!/bin/bash\necho stop\n"})
    for name in ("peque", "qwen38-27b-1m"):
        services.recipes.start(name, wait=True)
    services.cluster.probe_all()
    assert modes(services) == {"spark1": "model", "spark2": "free", "spark3": "model"}
    return services


def test_every_model_that_was_loaded_comes_back(two, call):
    call("workshop_open", {"nodes": ["spark1", "spark2", "spark3"], "returns": {"at": "07:00"}})
    assert finish(two)["state"] == "done" and set(modes(two).values()) == {"workshop"}
    plan = call("workshop_plan", {"action": "close"})
    assert {plan["recipe"], *(x["recipe"] for x in plan["also"])} == {"peque", "qwen38-27b-1m"} and plan["steps"][-1]["id"] == "also"
    two.workshop.bring_back()                          # as when its time comes
    op = finish(two, 40)
    assert op["state"] == "done", op
    assert modes(two)["spark1"] == modes(two)["spark3"] == "model" and two.workshop.status()["returns"] is None


def test_only_one_of_them_and_the_other_keeps_its_return(two, call):
    call("workshop_open", {"nodes": ["spark1", "spark3"], "returns": {"at": "07:00"}})
    finish(two)
    call("workshop_close", {"recipe": "peque", "only": True, "grace_s": 0})
    assert finish(two, 40)["state"] == "done"
    assert modes(two)["spark1"] == "model" and modes(two)["spark3"] == "workshop"
    st = two.workshop.status()
    assert st["returns"]["at"] and st["model"]["recipe"] == "qwen38-27b-1m"
    call("workshop_close", {"grace_s": 0})
    assert finish(two, 40)["state"] == "done" and modes(two)["spark3"] == "model"


def test_one_that_does_not_load_does_not_take_the_other_down(two, call, monkeypatch):
    call("workshop_open", {"nodes": ["spark1", "spark3"]})
    finish(two)
    first = two.workshop.return_recipe()
    told, load = [], two.workshop._load
    monkeypatch.setattr(two.workshop, "_push", lambda title, body, **kw: told.append(title))

    def fails(recipe, step):
        if recipe != first:
            raise SparkError("remote_failed", "No memory.")
        load(recipe, step)

    monkeypatch.setattr(two.workshop, "_load", fails)
    call("workshop_close", {"grace_s": 0})
    assert finish(two, 40)["state"] == "done" and two.recipes.get(first)["state"] == "running" and len(told) == 1


def test_loading_a_model_over_work_asks_first(loaded, call, world):
    call("workshop_open", {"nodes": ["spark3"]})
    finish(loaded)
    call("workshop_hold", {"key": "voz", "node": "spark3", "who": "Calíope", "what": "Entrena"})
    r = call("deploy_start", {"recipe": "qwen38-27b-1m"}, status=409)
    assert "Calíope" in r["error"] and r["workshop"]["spark3"] and "workshop_close" in r["hint"]
    call("workshop_release", {"key": "voz"})
    assert call("deploy_start", {"recipe": "qwen38-27b-1m", "wait": True})["state"] == "running"


def test_a_workshop_opens_at_its_time(loaded, call):
    p = call("workshop_open", {"nodes": ["spark1"], "at": "+2h", "returns": {"at": "07:00"}, "by": "test"})
    assert p["kind"] == "open" and p["state"] == "scheduled" and p["node_names"] == ["Spark1"] and p["title"] == "Spark1"
    assert call("workshop_status")["scheduled"][0]["id"] == p["id"] and modes(loaded)["spark1"] == "model"
    again = call("workshop_open", {"nodes": ["spark1", "spark2"], "at": "+3h"})
    assert again["id"] == p["id"] and again["nodes"] == ["spark1", "spark2"] and again["returns"] is None
    call("workshop_open", {"nodes": ["spark1"], "at": "+3h", "returns": {"at": time.time() + 60}}, status=400)
    call("plan_change", {"plan": p["id"], "at": "+0m"})
    end = time.monotonic() + 20
    while time.monotonic() < end and loaded.plans.get(p["id"])["state"] != "done":
        loaded.plans.tick()
        time.sleep(0.05)
    assert loaded.plans.get(p["id"])["state"] == "done" and modes(loaded)["spark1"] == modes(loaded)["spark2"] == "workshop"
    assert call("workshop_status")["scheduled"] == []


def test_close_warns_stops_loads_and_asks(loaded, call, world):
    call("workshop_open")
    finish(loaded)
    world.workshop["spark2"]["uses"] = [{"kind": "copy", "name": "hub-ana", "processes": 3, "cpu": 180.0, "rss": 10**9, "gpu_mb": 0, "ports": [23001], "started": time.time(), "commands": ["pytest"]}]
    loaded.workshop.look()
    plan = call("workshop_plan", {"action": "close"})
    assert plan["recipe"] == "glm53-tp3" and plan["grace_s"] == 120 and plan["stops"][0]["working"][0]["name"] == "hub-ana"
    call("workshop_close", {"grace_s": 0.3})
    op = finish(loaded, 40)
    assert op["state"] == "done", op
    assert op["answer"]["text"] == "listo"
    assert world.workshop["spark2"]["uses"] == [] and world.workshop["spark2"]["notice"] is None
    assert not world.workshop["spark1"]["bell"]["up"]
    assert set(modes(loaded).values()) == {"model"}
    st = loaded.workshop.status()
    assert st["history"][0]["state"] == "done" and st["model"]["load_from"] == "measured"


def test_one_workshop_closes_and_nothing_is_loaded(loaded, call, world):
    call("workshop_open")
    finish(loaded)
    world.workshop["spark2"]["uses"] = [{"kind": "copy", "name": "hub-ana", "processes": 3, "cpu": 180.0, "rss": 10**9, "gpu_mb": 0, "ports": [23001], "started": time.time(), "commands": ["pytest"]}]
    loaded.workshop.hold("hub-ana", node="spark2", who="Ana", what="notes")
    loaded.workshop.look()
    plan = call("workshop_plan", {"action": "leave", "nodes": ["spark2"]})
    assert plan["nodes"] == ["spark2"] and [s["id"] for s in plan["steps"]] == ["warn", "stop"] and plan["seconds"] >= 120 and not plan["unloads"]
    assert plan["stops"][0]["working"][0]["name"] == "Ana"
    call("workshop_close", {"load": False, "nodes": ["spark2"], "grace_s": 0.3})
    op = finish(loaded)
    assert (op["kind"], op["state"]) == ("leave", "done"), op
    assert modes(loaded) == {"spark1": "workshop", "spark2": "free", "spark3": "workshop"} and not world.serving
    assert world.workshop["spark2"]["uses"] == [] and world.workshop["spark2"]["notice"] is None and not loaded.workshop.holds("spark2")
    assert loaded.workshop.status()["model"]["recipe"] == "glm53-tp3", "the model can still come back"
    with pytest.raises(SparkError):
        loaded.workshop.leave(["spark2"])
    loaded.workshop.close(grace_s=0)
    assert finish(loaded, 40)["state"] == "done" and set(modes(loaded).values()) == {"model"}


def test_close_fails_out_loud_when_the_model_does_not_answer(loaded, world):
    loaded.workshop.open()
    finish(loaded)
    world.mute = True
    loaded.workshop.close(grace_s=0)
    op = finish(loaded, 60)
    assert op["state"] == "failed" and "does not answer" in op["error"]["en"]
    assert op["steps"][-1]["state"] == "failed"


def test_close_can_be_cancelled_during_the_warning(loaded, world):
    loaded.workshop.open()
    finish(loaded)
    world.workshop["spark1"]["uses"] = [{"kind": "copy", "name": "x", "processes": 1, "cpu": 99.0, "rss": 1, "gpu_mb": 0, "ports": [], "started": 1.0, "commands": ["x"]}]
    loaded.workshop.close(grace_s=30)
    time.sleep(0.3)
    assert world.workshop["spark1"]["notice"]["es"].startswith("El taller se cierra")
    loaded.workshop.cancel()
    assert finish(loaded)["state"] == "cancelled"
    assert world.workshop["spark1"]["notice"] is None and modes(loaded)["spark1"] == "workshop"


def test_what_does_not_stop_keeps_the_model_out(loaded, world):
    loaded.workshop.open()
    finish(loaded)
    world.workshop["spark1"]["uses"] = [{"kind": "copy", "name": "terco", "stuck": True, "processes": 1, "cpu": 0.0, "rss": 1, "gpu_mb": 0, "ports": [], "started": 1.0, "commands": ["terco"]}]
    loaded.workshop.close(grace_s=0)
    op = finish(loaded)
    assert op["state"] == "failed" and "terco" in op["error"]["es"]
    assert not world.serving


def test_it_comes_back_at_its_time_and_tells(loaded, world, monkeypatch):
    told = []
    loaded.workshop.notify = lambda title, body, **k: told.append(title)
    loaded.workshop.open(returns={"at": time.time() + 0.2, "grace_s": 0})
    finish(loaded)
    time.sleep(0.3)
    loaded.workshop.tick()
    op = finish(loaded, 40)
    assert op["state"] == "done" and op["why"] == "at"
    loaded.workshop.tick()
    assert told == ["El modelo ha vuelto"] and loaded.workshop.data["returns"] is None


def test_a_failed_return_is_tried_again_later(loaded, world):
    told = []
    loaded.workshop.notify = lambda title, body, **k: told.append((title, body))
    loaded.workshop.open(returns={"at": time.time() + 0.1, "grace_s": 0})
    finish(loaded)
    world.mute = True
    time.sleep(0.15)
    loaded.workshop.tick()
    finish(loaded, 60)
    loaded.workshop.tick()
    r = loaded.workshop.data["returns"]
    assert r["tries"] == 1 and r["next_try"] > time.time() and "otra vez" in told[0][1]
    said = iter([False])                                      # still dumb when it is asked first: it is loaded again from scratch
    loaded.workshop.ask = lambda *a: {"ok": next(said, True), "text": "listo", "seconds": 0.1, "error": "nada"}
    r["next_try"] = time.time() - 1
    loaded.workshop.tick()
    op = finish(loaded, 40)
    assert op["state"] == "done" and any("a medias" in (s["detail"] or {}).get("es", "") or s["id"] == "load" for s in op["steps"])
    assert loaded.workshop.data["returns"] is None


def test_a_return_finds_the_model_already_there(loaded, world):
    loaded.workshop.open(returns={"at": time.time() + 0.1, "grace_s": 0})
    finish(loaded)
    loaded.recipes.start("glm53-tp3", wait=True)              # loaded by hand from another page
    loaded.cluster.probe_all()
    time.sleep(0.15)
    loaded.workshop.tick()
    assert loaded.workshop.data["returns"] is None and not loaded.workshop.data["nodes"]
    assert set(modes(loaded).values()) == {"model"}


def test_it_comes_back_when_nothing_is_left_to_do(loaded, world):
    loaded.workshop.open(returns={"idle": True, "idle_min": 1, "grace_s": 0})
    finish(loaded)
    loaded.workshop.hold("hub-ana", node="spark1", who="ana", what="arreglando la barra", progress=0.4)
    loaded.workshop.tick()
    assert loaded.workshop.quiet_since() is None
    assert loaded.workshop.status()["sparks"][0]["doing"][0]["name"] == "ana"
    loaded.workshop.let_go("hub-ana")
    loaded.workshop.look()
    loaded.workshop.tick()
    assert loaded.workshop.operation["kind"] == "open"         # quiet, but not for long enough yet
    loaded.workshop.data["quiet_since"] = time.time() - 90
    for v in loaded.workshop.data["nodes"].values():
        v["since"] = time.time() - 100
    loaded.workshop.tick()
    assert finish(loaded, 40)["why"] == "idle"


def test_the_doorbell_brings_the_model_back_only_if_agreed(loaded, call, world):
    loaded.workshop.open()
    finish(loaded)
    r = call("workshop_need_model", {"who": "Faustus", "why": "una pregunta"})
    assert r["returning"] is False and r["demand"]["count"] == 1
    call("workshop_return", {"returns": {"demand": True, "grace_s": 0}})
    r = call("workshop_need_model", {"who": "Hermes", "person": False})
    assert r["returning"] is False
    world.workshop["spark1"]["bell"].update(asked=1, last={"from": "198.51.100.7", "agent": "openai", "origin": ""})
    loaded.workshop.look()
    loaded.workshop.tick()
    op = finish(loaded, 40)
    assert op["why"] == "demand" and op["state"] == "done"


def test_a_return_cut_by_a_restart_is_taken_up_again(loaded, world, tmp_path):
    from prometheus_hoard.services import Services

    loaded.workshop.open()
    finish(loaded)
    loaded.workshop.data["operation"] = {**loaded.workshop.operation, "kind": "close", "state": "running", "recipe": "glm53-tp3"}
    loaded.workshop._save()
    again = Services(loaded.config, world=world)
    try:
        again.cluster.probe_all()
        assert again.workshop.operation["state"] == "interrupted"
        again.workshop.tick()
        assert finish(again, 40)["state"] == "done"
    finally:
        again.stop()


def test_clean_returns():
    now = time.mktime((2026, 12, 21, 23, 0, 0, 0, 0, -1))
    assert clean_returns({"at": "07:00"}, now)["at"] == time.mktime((2026, 12, 22, 7, 0, 0, 0, 0, -1))
    assert clean_returns({"at": "23:30"}, now)["at"] == time.mktime((2026, 12, 21, 23, 30, 0, 0, 0, -1))
    for bad in ({}, {"at": "ayer"}, {"at": [1]}):
        with pytest.raises(SparkError):
            clean_returns(bad, now)


def test_progress_is_the_last_line_that_says_it():
    log = '@@{"progress": 0.1}\nruido\n@@{"progress": 0.5, "es": "Mitad"}\n@@{roto\nTraceback'
    assert progress_of(log) == {"progress": 0.5, "es": "Mitad"} and progress_of("nada") is None


# ------------------------------------------------------------------------------------------------ heavy work
def test_every_kind_is_whole():
    kinds = Kinds()
    for k in kinds.list():
        assert k["name"]["es"] and k["name"]["en"] and k["status"] in ("ready", "partial", "no"), k["id"]
        if k["status"] == "no":
            assert k["why_not"]["es"], k["id"]
            continue
        files = kinds.files(kinds.get(k["id"]))
        assert "run.py" in files and "run_task.sh" in files and "taller.py" in files, k["id"]
        compile(files["run.py"], k["id"], "exec")
        for p in k.get("params") or []:
            assert p["type"] in ("int", "number", "bool", "choice", "text", "json") and p["name"]["es"], (k["id"], p["id"])
            if p["type"] == "choice":
                assert p.get("default") in [c["value"] for c in p["choices"]], (k["id"], p["id"])
        assert kinds.params(kinds.get(k["id"]), {p["id"]: "x" for p in k.get("params") or [] if p.get("required") and p["type"] == "text"} |
                            {p["id"]: [] for p in k.get("params") or [] if p.get("required") and p["type"] == "json"}) is not None


def test_a_task_waits_for_a_workshop_and_then_runs(loaded, client, call, tmp_path, world):
    loaded.tasks.kinds = kind(tmp_path)
    up = client.post("/api/workshop/files", files=[("files", ("nota rara?.txt", io.BytesIO(b"hola"), "text/plain"))]).json()["files"][0]
    t = call("workshop_task_start", {"kind": "eco", "inputs": [up["upload"]], "params": {"words": "5"}, "title": "Prueba"})
    assert t["state"] == "queued" and "Spark libre" in t["waiting"]["es"] and t["params"] == {"words": 5, "tone": "a"}
    call("workshop_open", {"nodes": ["spark2"]})
    finish(loaded)
    deadline = time.time() + 15
    while time.time() < deadline and t["state"] not in ("done", "failed"):
        time.sleep(0.05)
        t = client.get(f"/api/workshop/tasks/{t['id']}").json()
    assert t["state"] == "done", t
    assert t["node"] == "spark2" and t["result"]["summary"]["es"] == "Hecho (demo)" and t["outputs"][0]["name"] == "resultado.txt"
    assert client.get(t["outputs"][0]["view"]).json() == {"words": 5, "tone": "a"}
    assert not list((loaded.config.data_dir / "workshop" / "in").glob("*"))
    assert loaded.tasks.installed["spark2"] == [f"eco:{loaded.tasks.kinds.get('eco')['version']}"]
    call("workshop_task_remove", {"task": t["id"]})
    assert call("workshop_tasks")["tasks"] == []


def test_a_spark_without_a_model_takes_a_task_by_itself(two, call, tmp_path, world):
    two.tasks.kinds = kind(tmp_path)
    t = call("workshop_task_start", {"kind": "eco", "params": {"words": "5"}, "title": "Sola"})
    two.tasks.tick()
    assert two.workshop.operation["nodes"] == ["spark2"] and not two.workshop.operation.get("unloads")
    finish(two)
    deadline = time.time() + 15
    while time.time() < deadline and t["state"] not in ("done", "failed"):
        time.sleep(0.05)
        two.tasks.tick()
        t = two.tasks.get(t["id"])
    assert t["state"] == "done" and t["node"] == "spark2", t
    assert modes(two) == {"spark1": "model", "spark2": "workshop", "spark3": "model"}


def test_a_reserved_spark_is_never_lent(two, call, tmp_path):
    two.workshop.reserved = lambda node: True
    assert two.workshop.lend() is False and two.workshop.operation is None


def test_who_works_without_a_model_is_told_on_the_first_page(two, call, world):
    world.workshop["spark2"]["uses"] = [
        {"kind": "copy", "name": "atlas", "processes": 3, "cpu": 240.0, "rss": 2**30, "gpu_mb": 0, "ports": [], "started": 1.0, "commands": ["pytest"]},
        {"kind": "copy", "name": "quieta", "processes": 1, "cpu": 0.0, "rss": 2**20, "gpu_mb": 0, "ports": [], "started": 1.0, "commands": ["sleep"]}]
    two.overview()                                       # asked for: the next look goes in
    two.workshop.tick()
    row = next(n for n in two.overview()["nodes"] if n["id"] == "spark2")
    assert row["mode"] == "free" and row["working"] == ["atlas"]
    assert next(s for s in two.workshop.status()["sparks"] if s["id"] == "spark2")["working"] == 1


def test_one_task_at_a_time_on_each_gpu(loaded, call, tmp_path, world):
    world.job_s = 5
    loaded.tasks.kinds = kind(tmp_path, gpu=True, memory_gb=20)
    loaded.workshop.data["nodes"] = {"spark1": {"open": True, "since": time.time()}, "spark2": {"open": True, "since": time.time()}}
    loaded.recipes.state["glm53-tp3"]["state"] = "stopped"
    world.serving.clear()
    loaded.cluster.probe_all()
    ids = [call("workshop_task_start", {"kind": "eco", "title": f"n{i}"})["id"] for i in range(3)]
    time.sleep(0.4)
    rows = {t["id"]: t for t in call("workshop_tasks", {"state": "active"})["tasks"]}
    assert sorted(rows[i]["node"] for i in ids[:2]) == ["spark1", "spark2"]
    assert rows[ids[2]]["state"] == "queued" and "GPU" in rows[ids[2]]["waiting"]["es"]
    assert call("workshop_task_cancel", {"task": ids[0]})["state"] == "cancelled"
    call("workshop_task_get", {"task": ids[2]})
    time.sleep(0.4)
    assert loaded.tasks.get(ids[2])["node"]
    again = call("workshop_task_retry", {"task": ids[0]})
    assert again["id"] != ids[0] and again["title"] == "n0"


def test_what_a_task_is_given_is_checked(loaded, call, tmp_path):
    loaded.tasks.kinds = kind(tmp_path)
    for args, word in [({"kind": "nada"}, "nada"), ({"kind": "eco", "params": {"words": 12}}, "words"), ({"kind": "eco", "params": {"tone": "z"}}, "tone"),
                       ({"kind": "eco", "params": {"otro": 1}}, "otro"), ({"kind": "eco", "inputs": ["foto.png"]}, "spark2:/path"),
                       ({"kind": "eco", "inputs": [{"name": "a.png", "b64": "aG9sYQ=="}]}, ".txt"), ({"kind": "eco", "inputs": ["up_nada"]}, "up_nada")]:
        r = loaded and call("workshop_task_start", args, status=404 if word in ("nada", "up_nada") else 400)
        assert word in r["error"] + str(r.get("hint")), r


def test_closing_the_app_leaves_the_tools_listed(call):
    names = {t["name"] for t in __import__("prometheus_hoard.agent_tools", fromlist=["x"]).tool_catalog()}
    assert {"workshop_status", "workshop_plan", "workshop_open", "workshop_close", "workshop_return", "workshop_cancel", "workshop_need_model", "workshop_hold",
            "workshop_release", "workshop_kinds", "workshop_task_start", "workshop_tasks", "workshop_task_get", "workshop_task_cancel", "workshop_task_retry",
            "workshop_task_remove"} <= names
    assert call("workshop_hold", {"key": "k", "node": "spark1", "who": "yo"})["node"] == "spark1"
    assert call("workshop_release", {"key": "k"})["released"] is True
    call("workshop_cancel", status=400)
    assert "kinds" in call("workshop_kinds")


def test_loading_from_anywhere_takes_the_bell_off_the_port(loaded):
    w = loaded.workshop
    w.open()
    assert finish(loaded)["state"] == "done"
    r = loaded.recipes.load("glm53-tp3")
    assert w.data["bell"] == {"node": r["head"], "port": r["port"]}
    loaded.recipes.start("glm53-tp3", wait=True)              # not from the workshop: from the models page, a plan, another app
    assert loaded.recipes.get("glm53-tp3")["state"] == "running" and w.data["bell"] is None


def test_a_server_started_inside_a_workshop_is_work_not_the_model(loaded, world):
    w = loaded.workshop
    w.open()
    finish(loaded)
    found = {"recipe": "spark1-9911", "title": "otro", "node": "spark1", "nodes": ["spark1"], "port": 9911, "up": True, "base_url": "http://x"}
    loaded.recipes.detected = lambda deps=None, **k: [found]
    assert modes(loaded)["spark1"] == "workshop"
    w.data["nodes"].clear()
    w.seen.clear()
    assert w._holding(loaded.recipes.deployments())["spark1"]["foreign"] is True


def test_progress_never_goes_back(loaded):
    w = loaded.workshop
    w.data["operation"] = {"id": "x", "kind": "open", "nodes": ["spark1"], "names": [], "state": "running", "started": 100.0, "log": [],
                           "steps": [{"id": "prepare", "name": {}, "expected": 20.0, "state": "running", "started": 100.0, "seconds": None},
                                     {"id": "bell", "name": {}, "expected": 3.0, "state": "pending", "started": None, "seconds": None}]}
    seen = []
    for t in (0, 5, 15, 19, 25, 60, 600):
        w.clock = lambda t=t: 100.0 + t
        seen.append(w._operation_view())
    shares = [v["progress"] for v in seen]
    assert shares == sorted(shares) and shares[-1] < 1
    assert seen[1]["left_s"] == 18 and seen[-1]["left_s"] is None          # far beyond what it ever took: no invented figure
    w.data["operation"] = None


def test_a_return_at_a_time_says_when_the_model_will_answer(loaded, call):
    w = loaded.workshop
    w.data["times"]["load:glm53-tp3"] = [300.0]
    call("workshop_open", {"nodes": ["spark1"], "returns": {"at": "07:00"}})
    finish(loaded)
    returns = call("workshop_status")["returns"]
    assert returns["at"] and returns["ready_at"] == round(returns["at"] + 330) and returns["grace_s"] is None


def test_a_task_that_does_not_fit_waits_and_tries_again(loaded, call, world, tmp_path):
    w, tasks = loaded.workshop, loaded.tasks
    tasks.kinds = kind(tmp_path, gpu=True)
    w.open()
    finish(loaded)
    world.job_s = 30
    x = tasks.get(call("workshop_task_start", {"kind": "eco"})["id"])
    deadline = time.time() + 10
    while time.time() < deadline and x["state"] != "running":
        time.sleep(0.05)
    assert x["state"] == "running"
    get, refresh = tasks.jobs.get_raw, tasks.jobs.refresh
    tasks.jobs.refresh = lambda ids: None
    tasks.jobs.get_raw = lambda job: {**get(job), "state": "failed", "log": "torch.AcceleratorError: CUDA error: out of memory\nSearch for the allocation"}
    tasks.tick()
    assert x["state"] == "queued" and x["tries"] == 1 and not x["node"]
    tasks.tick()
    assert x["state"] == "queued" and "No cabía" in x["waiting"]["es"]
    x["tries"], x["not_before"] = 2, 0
    tasks.jobs.refresh, tasks.jobs.get_raw = refresh, get
    tasks.tick()
    while time.time() < deadline and x["state"] != "running":
        time.sleep(0.05)
    tasks.jobs.refresh = lambda ids: None
    tasks.jobs.get_raw = lambda job: {**get(job), "state": "failed", "log": "CUDA out of memory"}
    tasks.tick()
    assert x["state"] == "failed" and "No ha cabido" in x["error"]["es"]


def test_the_page_is_served_as_one_module(client):
    r = client.get("/workshop/ui.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"] and "export function mount" in r.text
    assert client.get("/workshop/ui.css").status_code == 200
    assert client.get("/workshop/core.py").status_code == 404


def test_a_return_waits_for_the_sparks_that_are_off(loaded, world, monkeypatch):
    w = loaded.workshop
    w.open()
    finish(loaded)
    now = [time.time()]
    w.clock = lambda: now[0]
    w.set_returns({"at": now[0] + 60})
    node, off = type(loaded.cluster.node("spark2")), {"spark2"}
    real = node.online
    monkeypatch.setattr(node, "online", property(lambda self: self.id not in off and real.fget(self)))
    now[0] += 61
    w.tick()
    assert w.operation["kind"] == "open" and w.data["returns"]["next_try"] and not w.data["returns"].get("tries")
    assert w.outlook()["recipe"] == "glm53-tp3" and w.outlook()["modes"]["spark2"] == "offline" and not w.outlook()["changing"]
    off.clear()
    now[0] += 61
    w.tick()
    assert w.operation["kind"] == "close" and finish(loaded)["state"] == "done"
    assert set(w.modes().values()) == {"model"} and w.data["returns"] is None


def test_another_part_of_the_app_can_bring_the_model_back(loaded):
    w = loaded.workshop
    w.open()
    finish(loaded)
    assert set(w.modes().values()) == {"workshop"}
    op = w.bring_back()
    assert op["kind"] == "close" and op["why"] == "house" and finish(loaded)["state"] == "done"


def test_the_gpu_clock_gets_a_ceiling_and_keeps_it(loaded, world):
    w = loaded.workshop
    w.open(["spark1"])
    finish(loaded)
    assert w.data["capped"] == {"spark1": 2200} and any("2200 MHz" in ln for ln in w.operation["log"])
    w.close()
    assert finish(loaded)["state"] == "done" and world.workshop["spark1"]["gpu_mhz"] == 2200        # the model does not take it away
    assert not world.workshop["spark1"]["guard"]["up"]


def test_no_job_goes_to_a_gpu_without_a_ceiling_on_its_clock(loaded, call, tmp_path, world):
    w, tasks = loaded.workshop, loaded.tasks
    tasks.kinds = kind(tmp_path, gpu=True)
    w.open(["spark1"])
    finish(loaded)
    world.workshop["spark1"]["gpu_uncapped"] = True              # somebody took it away after the workshop opened
    x = tasks.get(call("workshop_task_start", {"kind": "eco"})["id"])
    until = time.time() + 10
    while time.time() < until and not x.get("held"):
        time.sleep(0.02)
    tasks.tick()
    assert x["state"] == "queued" and not x["job"] and "nvidia-smi -lgc 300,2200" in x["waiting"]["es"] and "spark1" not in w.data["capped"]
    world.workshop["spark1"]["gpu_uncapped"] = False
    x["not_before"] = 0
    tasks.tick()
    while time.time() < until and x["state"] not in ("running", "done"):
        time.sleep(0.02)
    assert x["state"] in ("running", "done") and not x["held"] and w.data["capped"] == {"spark1": 2200}


def test_the_gpu_or_the_cores_at_full_never_both_and_nothing_when_hot(loaded, call, tmp_path, world):
    w, tasks = loaded.workshop, loaded.tasks
    tasks.kinds = kind(tmp_path)
    w.open(["spark1"])
    finish(loaded)
    node, job = loaded.cluster.node("spark1"), lambda **needs: {"kind": "eco", "params": {"needs": needs}, "want": "spark1"}
    assert tasks.place(job(gpu=True))[0] is node and tasks.place(job(cores=9))[0] is node
    tasks.tasks["x"] = {**job(gpu=True), "id": "x", "title": "Malla", "node": "spark1", "state": "running", "started": time.time(), "created": time.time(), "inputs": []}
    assert "GPU está trabajando" in tasks.place(job(cores=9))[1]["es"] and tasks.place(job(cores=2))[0] is node      # something light does fit
    tasks.tasks["x"]["params"]["needs"] = {"gpu": False, "cores": 9}
    assert "los núcleos están con «Malla»" in tasks.place(job(gpu=True, cores=1))[1]["es"]
    tasks.tasks.clear()
    node.metrics["gpu"]["temp_c"] = 91
    assert "91 °C" in tasks.place(job(cores=1))[1]["es"]


def test_sixteen_agents_on_a_spark_and_not_one_more(loaded, call):
    w = loaded.workshop
    w.open(["spark1", "spark2"])
    finish(loaded)
    for i in range(16):
        call("workshop_hold", {"key": f"c{i}", "node": "spark1", "who": f"a{i}"})
    call("workshop_hold", {"key": "c3", "node": "spark1", "who": "a3", "progress": 0.5})                    # whoever is already there renews
    with pytest.raises(SparkError) as err:
        w.hold("c16", node="spark1", who="otro")
    assert err.value.code == "busy" and err.value.details["room"] == ["Spark2"]
    spark = next(x for x in w.status()["sparks"] if x["id"] == "spark1")
    assert spark["agents"] == 16 and spark["guard"]["cores"] == 9


def test_the_machine_that_carries_the_house_is_not_offered(loaded, call):
    w = loaded.workshop
    w.host = loaded.cluster.node("spark3").metrics.setdefault("hostname", "spark3")
    plan = call("workshop_plan", {"action": "open"})
    assert plan["nodes"] == ["spark1", "spark2"] and "servicios de la casa" in w.status()["sparks"][2]["reserved"]["es"]
    with pytest.raises(SparkError, match="Spark3"):
        w.open(["spark2", "spark3"])
    loaded.settings.update({"workshop_reserved": []})
    assert call("workshop_plan", {"action": "open"})["nodes"] == ["spark1", "spark2", "spark3"]


def test_a_spark_that_restarted_gets_its_limits_back(loaded, world):
    w = loaded.workshop
    w.open(["spark1"])
    finish(loaded)
    w.look()
    world.workshop["spark1"]["guard"] = {"up": False}
    w.look()
    w.tick()
    w.look()
    assert w.seen["spark1"]["guard"]["up"]
    # and one that kept the guard of an earlier version gets today's
    world.workshop["spark1"]["guard"]["code"] = "otro"
    w._protected = 0.0
    w.look()
    w.tick()
    w.look()
    assert w.seen["spark1"]["guard"]["code"] == w._guard_code()


@pytest.mark.skipif(sys.platform != "linux", reason="it reads /proc")
def test_the_guard_pauses_the_gpu_jobs_before_the_heat_and_shares_out_the_cores(tmp_path):
    root, bin_ = tmp_path / "work", tmp_path / "bin"
    (root / "jobs").mkdir(parents=True)
    bin_.mkdir()
    job = subprocess.Popen(["sleep", "60"], cwd=root / "jobs")
    other = subprocess.Popen(["sleep", "60"], cwd="/")                       # on the same GPU, but not of the workshop
    (bin_ / "nvidia-smi").write_text(f'#!/bin/bash\ncase "$1" in *compute*) echo {job.pid}; echo {other.pid};; *) cat {tmp_path}/gpu;; esac\n')
    (bin_ / "systemctl").write_text(f'#!/bin/bash\n[ "$1" = show ] && {{ echo 8s; exit; }}\ncase "$3" in docker*) echo "$3 $4" >> {tmp_path}/boxes;; *) echo "$4" >> {tmp_path}/quota;; esac\n')
    for i, folder in ((7, f"{root}/jobs/wt_1/out"), (8, "/srv/otra")):               # two containers: one of a job of the workshop, one of the house
        (tmp_path / f"scopes/docker-{i}.scope").mkdir(parents=True)
        (tmp_path / f"scopes/docker-{i}.scope/cgroup.procs").write_text(f"{i}\n")
        (tmp_path / f"proc/{i}").mkdir(parents=True)
        (tmp_path / f"proc/{i}/mountinfo").write_text(f"5 1 8:2 {folder} /out rw - ext4 d rw\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    (tmp_path / "gpu").write_text("60, 0, 200")
    (tmp_path / "conf.json").write_text(json.dumps({"root": str(root), "state": str(tmp_path / "state.json"), "uid": os.getuid(), "cores": 9, "cores_gpu": 4, "cut_c": 84, "board_cut_c": 500, "had": 7.5,
                                                    "scopes": str(tmp_path / "scopes"), "proc": str(tmp_path / "proc"), "code": "c0"}))
    guard = subprocess.Popen([sys.executable, "prometheus_hoard/remote/guard.py", str(tmp_path / "conf.json")], env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"})

    def until(what, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            try:
                state = json.loads((tmp_path / "state.json").read_text())
                if what(state):
                    return state
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        raise AssertionError((tmp_path / "state.json").read_text())

    def stopped(pid):
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] == "T"

    try:
        until(lambda s: s["cores"] == 9 and s["level"] == "ok")
        (tmp_path / "gpu").write_text("70, 96, 2100")
        until(lambda s: s["cores"] == 4 and s["gpu_busy"])
        (tmp_path / "gpu").write_text("85, 96, 2100")
        assert until(lambda s: s["level"] == "cut" and s["paused"])["paused"] == [job.pid]
        assert stopped(job.pid) and not stopped(other.pid)
        until(lambda s: s["containers"] == 1 and s["code"] == "c0")
        assert (tmp_path / "boxes").read_text().splitlines() == ["docker-7.scope CPUQuota=200%"]          # it is outside the person's cores: it gets its own limit
        (tmp_path / "gpu").write_text("79, 0, 200")
        time.sleep(2.5)
        assert stopped(job.pid)                                              # not cool yet
        (tmp_path / "gpu").write_text("70, 0, 200")
        assert until(lambda s: s["level"] == "ok" and not s["paused"])["cores"] == 2          # the cores come back when it has held
        assert not stopped(job.pid)
        assert (tmp_path / "boxes").read_text().splitlines()[1:] == ["docker-7.scope CPUQuota=800%"]      # and the one it had comes back
    finally:
        guard.terminate()
        guard.wait(10)
        job.kill()
        other.kill()
    quotas = (tmp_path / "quota").read_text().split()
    assert quotas[:3] == ["CPUQuota=900%", "CPUQuota=400%", "CPUQuota=200%"] and quotas[-1] == "CPUQuota=750%"      # ended: the cores as they were
    assert not (tmp_path / "state.json").exists()


def test_a_service_of_the_machine_is_never_part_of_the_workshop(monkeypatch, tmp_path, capsys):
    import runpy

    monkeypatch.setattr(sys, "argv", ["workshop.py", json.dumps({"op": "notice", "root": str(tmp_path)})])
    from prometheus_hoard.workshop.core import REMOTE_DIR

    ops = runpy.run_path(str(REMOTE_DIR / "workshop.py"))
    groups = {"1": "0::/user.slice/user-1000.slice/user@1000.service/app.slice/faustus.service\n", "2": "0::/user.slice/user-1000.slice/session-41.scope\n",
              "3": "0::/user.slice/user-1000.slice/user@1000.service/init.scope\n", "4": "0::/user.slice/user-1000.slice/user@1000.service/app.slice/run-r12ab.service\n", "5": "0::/system.slice/taller-guard.service\n"}
    ops["service"].__globals__["read"] = lambda path, default="": groups.get(path.split("/")[2], default)
    assert [ops["service"](n) for n in range(1, 6)] == ["faustus.service", "", "", "", ""]


# ---------------------------------------------------------------------- the rhythm of each Spark
def test_a_title_in_parts_says_which_piece_a_spark_is_on():
    here = ("spark4", "Spark4")
    assert said_in("AC | Boomer | montaje | spark4", here) == {"project": "AC", "piece": "Boomer", "step": "montaje"}
    assert said_in("AC | Boomer | corte | fino", here) == {"project": "AC", "piece": "Boomer", "step": "corte | fino"}
    assert said_in("Boomer | montaje", here) == {"project": "", "piece": "Boomer", "step": "montaje"}
    assert said_in("spark4", here)["piece"] == "spark4" and said_in("Un dragón a|b", here) == {"project": "", "piece": "Un dragón a|b", "step": ""}


def test_a_spark_tells_its_last_job_and_how_long_it_has_been_waiting(loaded, call, tmp_path, world):
    tasks, now = loaded.tasks, [time.time()]
    tasks.kinds = kind(tmp_path)
    call("workshop_open", {"nodes": ["spark2"]})
    finish(loaded)

    def work():
        return next(x for x in loaded.workshop.status()["sparks"] if x["id"] == "spark2")["work"]

    since = loaded.workshop.data["nodes"]["spark2"]["since"]
    tasks.clock = lambda: now[0]
    now[0] = since + 30
    assert work() == {"pieces": [], "running": 0, "queued": 0, "last": None, "waiting_s": 30.0, "late": False}      # opened, and nobody has sent anything yet
    world.job_s = 0.3
    t = call("workshop_task_start", {"kind": "eco", "node": "spark2", "title": "AC | Boomer | montaje | spark2"})
    assert work()["running"] + work()["queued"] == 1 and work()["waiting_s"] is None
    assert work()["pieces"] == (["Boomer"] if work()["running"] else [])
    row = next(d for d in loaded.workshop._doing("spark2") if d["kind"] == "task")
    assert (row["piece"], row["step"]) == ("Boomer", "montaje")
    deadline = time.time() + 15
    while time.time() < deadline and tasks.get(t["id"])["state"] not in ("done", "failed"):
        time.sleep(0.05)
        tasks.tick()
    now[0] += 40
    w = work()
    assert w["last"]["piece"] == "Boomer" and w["last"]["step"] == "montaje" and w["last"]["state"] == "done" and w["pieces"] == ["Boomer"] and w["waiting_s"] == 40 and not w["late"]
    now[0] += LATE_S
    assert work()["late"]                                          # nobody has sent anything for a while: it is not somebody looking at a result
    call("workshop_hold", {"key": "ana", "node": "spark2", "who": "ana"})
    assert not work()["late"] and work()["waiting_s"] > LATE_S      # but there is an agent on it
    call("workshop_release", {"key": "ana"})
    # what its processes said a moment before it ended is not work left behind; what is still there later is, with its name
    world.workshop["spark2"]["uses"] = [{"kind": "task", "name": t["id"], "processes": 1, "cpu": 90.0, "rss": 1, "gpu_mb": 0, "ports": [], "started": 1.0, "commands": ["run.py"]}]
    ended = tasks.get(t["id"])["finished"]
    loaded.workshop.look()
    loaded.workshop.seen["spark2"]["read"] = ended - 1
    assert loaded.workshop._doing("spark2") == []
    loaded.workshop.seen["spark2"]["read"] = ended + 60
    assert [d["name"] for d in loaded.workshop._doing("spark2")] == ["AC | Boomer | montaje | spark2"]
    # it outlives the job, and the app
    call("workshop_task_remove", {"task": t["id"]})
    again = type(tasks)(loaded.workshop, tasks.jobs, tasks.files, tasks.path, tasks.spool, kinds=tasks.kinds)
    assert again.rhythm("spark2")["last"]["piece"] == "Boomer"
    loaded.workshop.tasks = tasks


def test_what_a_container_does_belongs_to_the_task_whose_folder_it_carries(tmp_path, monkeypatch):
    (tmp_path / "jobs").mkdir()
    monkeypatch.setattr(sys, "argv", ["workshop", json.dumps({"op": "notice", "root": str(tmp_path)})])
    g = {}
    exec(compile(open("prometheus_hoard/remote/workshop.py", encoding="utf-8").read(), "workshop", "exec"), g)  # noqa: S102 - the script as it is sent
    root = g["ROOT"]
    files = {"/proc/7/cgroup": "0::/system.slice/docker-c122b4.scope\n",
             "/proc/7/mountinfo": f"1 2 0:5 / / rw - overlay o rw\n3 1 8:2 {root}/jobs/wt_01A/out /prev ro - ext4 d rw\n4 1 8:2 {root}/jobs/wt_01B/in /in ro - ext4 d rw\n5 1 8:2 {root}/jobs/wt_01B/out /out rw - ext4 d rw\n",
             "/proc/8/cgroup": "0::/system.slice/docker-77.scope\n", "/proc/8/mountinfo": "1 2 0:5 / / rw - overlay o rw\n",
             "/proc/9/cgroup": "0::/user.slice/x.scope\n", "/proc/9/mountinfo": f"5 1 8:2 {root}/jobs/wt_01B/out /out rw - ext4 d rw\n"}
    g["read"] = lambda path, default="": files.get(path, default)
    assert g["contained"](7) == ("task", "wt_01B")                 # it works from the folder of an earlier one: it is the newest
    assert g["contained"](8) is None and g["contained"](9) is None


def test_a_link_that_leads_nowhere_does_not_keep_a_finished_job_running(loaded, call, tmp_path, world, monkeypatch, capsys):
    out = tmp_path / "work" / "jobs" / "wt_1" / "out"
    out.mkdir(parents=True)
    (out / "pieza.stl").write_text("x")
    (out / "trazos.json").symlink_to("/in/trazos.json")
    monkeypatch.setattr(sys, "argv", ["workshop", json.dumps({"op": "outputs", "root": str(tmp_path / "work"), "task": "wt_1"})])
    exec(compile(open("prometheus_hoard/remote/workshop.py", encoding="utf-8").read(), "workshop", "exec"), {})  # noqa: S102 - the script as it is sent
    assert [f["name"] for f in json.loads(capsys.readouterr().out)["files"]] == ["pieza.stl"]
    # and whatever else keeps its files from being read, it ends
    tasks, now = loaded.tasks, [time.time()]
    tasks.kinds, tasks.clock = kind(tmp_path), lambda: now[0]
    call("workshop_open", {"nodes": ["spark2"]})
    finish(loaded)
    helper = loaded.workshop.helper

    def broken(node, op, *a, **kw):
        if op == "outputs":
            raise SparkError("remote_failed", "FileNotFoundError")
        return helper(node, op, *a, **kw)

    monkeypatch.setattr(loaded.workshop, "helper", broken)
    t = tasks.get(call("workshop_task_start", {"kind": "eco", "node": "spark2"})["id"])
    deadline = time.time() + 15
    while time.time() < deadline and not t.get("unread_since"):
        time.sleep(0.05)
        tasks.tick()
    assert t["state"] == "running"
    now[0] += 200
    tasks.tick()
    assert t["state"] == "failed" and "no se pueden leer sus ficheros" in t["error"]["es"]
