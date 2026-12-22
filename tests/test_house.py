"""The house: what it notices, what it puts right by itself and when it calls, against the invented cluster and an invented clock."""

import json
import time

import pytest

from prometheus_hoard.house import House
from prometheus_hoard.house import checks
from prometheus_hoard.house.model import Doctor, judge, readable


class Clock:
    def __init__(self):
        self.t = time.time()

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        """Waiting inside a repair takes invented time."""
        if seconds >= 30:
            self.t += seconds
        time.sleep(min(seconds, 0.01))


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def house(services, world, tmp_path, clock, monkeypatch):
    world.job_s = 0.02
    monkeypatch.setattr("prometheus_hoard.house.night.PLACE_DIR", tmp_path / "place")
    services.settings.update({"house_copy": False, "house_mode": "away", "house_report": "never"})
    h = House(services, tmp_path / "data" / "house.json", clock=clock, sleep=clock.sleep, asker=world.quiz, sender=world.phone, hub=None, here="spark-spark3")
    keys = {"vapid": {"public_key": "x"}, "phones": [{"device_name": "demo"}]}
    monkeypatch.setattr(h.phone, "keys", lambda: keys)
    yield h
    h.close()


@pytest.fixture
def step(house, clock, services):
    """Rounds of the house, one a minute, waiting for whatever it started."""
    def go(rounds=1, seconds=60.0):
        for _ in range(rounds):
            clock.t += seconds
            services.cluster.probe_all()
            house.tick()
            end = time.monotonic() + 20
            while house._busy and time.monotonic() < end:
                time.sleep(0.01)
            assert not house._busy
        return house
    return go


@pytest.fixture
def model(services, world, step):
    services.recipes.start("glm53-tp3", wait=True)
    assert services.recipes.get("glm53-tp3")["state"] == "running"
    step(2)
    return "glm53-tp3"


def kinds(h):
    return [(x["kind"], bool(x.get("ended"))) for x in h.data["log"]]


def test_all_well_is_one_line_and_no_notice(house, step, model, world):
    step(12)
    st = house.status()
    assert st["notices"] == [] and st["model"]["state"] == "ok" and {a["state"] for a in st["apps"]} == {"ok"}
    assert house.line()["text"]["es"] == "Todo bien: el modelo contesta en 0,4 s."
    assert world.pushes == []


def test_a_service_that_hangs_is_restarted_and_nobody_is_told(house, step, world):
    step(2)
    world.home["units"] = {"hermes": {"health": {"code": 0, "error": "TimeoutError: timed out", "ms": 10000}}}
    step(2)
    assert "mended" not in world.home                       # twice is not enough: it may be busy
    step(4)
    assert world.home["mended"] == [("spark3", "restart", "hermes")]
    assert kinds(house) == [("app", True)] and world.pushes == []
    assert "Hermes se colgó" in house.line()["text"]["es"]


def test_after_three_tries_one_notice_with_its_button(house, step, world, call):
    step(2)
    world.home.update(units={"hermes": {"health": {"code": 503, "ms": 5}}}, stubborn=True)
    step(40)
    assert world.home["mended"].count(("spark3", "restart", "hermes")) == 3
    assert len(world.pushes) == 1
    push = world.pushes[0]
    assert "y aún no ha vuelto" in house.status()["log"][0]["text"]["es"]
    assert push["title"] == "Hermes no funciona" and push["kind"] == "house" and push["actions"][0]["title"] == "Reiniciar" and "hacer=restart" in push["actions"][0]["url"]
    world.home.pop("stubborn")
    note = house.status()["notices"][0]
    house.act(note["id"], "restart")
    time.sleep(0.2)
    step(4)
    assert house.status()["notices"] == []
    assert len(world.pushes) == 1                           # pressing it closes it: the phone is not told what its owner did


def test_when_it_gets_well_by_itself_the_notice_on_the_phone_changes(house, step, world):
    step(2)
    world.home.update(units={"hermes": {"health": {"code": 503, "ms": 5}}}, stubborn=True)
    step(40)
    world.home["units"] = {}
    step(3)
    assert [p["title"] for p in world.pushes] == ["Hermes no funciona", "Arreglado"]
    assert world.pushes[0]["id"] == world.pushes[1]["id"] and world.pushes[1]["urgency"] == "normal"


def test_the_hub_hears_what_happened_while_it_was_off(house, step, world, services, monkeypatch):
    """Each thing once when it needs a person and once when it is over, also after hours with the PC off."""
    from types import SimpleNamespace
    around, heard = [False], []
    house.hub = SimpleNamespace(hub_available=lambda: around[0], notify=lambda *a, **k: {"ok": True})
    emit = services.emit
    monkeypatch.setattr(services, "emit", lambda kind, data, wait=False: heard.append(data) or around[0] if kind == "house.happened" else emit(kind, data, wait=wait))
    step(2)
    world.home["units"] = {"hermes": {"health": {"code": 0, "error": "timed out", "ms": 10000}}}
    step(8)
    assert kinds(house) == [("app", True)] and heard == []
    world.home.update(units={"faustus": {"health": {"code": 503, "ms": 5}}}, stubborn=True)
    step(40)
    around[0] = True
    step(3)
    assert [(x["app"], bool(x["ended"])) for x in heard] == [("hermes", True), ("faustus", False)] and "se colgó" in heard[0]["es"] and "Faustus" in heard[1]["en"]
    world.home.update(units={}, stubborn=False)
    step(4)
    assert [(x["app"], bool(x["ended"])) for x in heard[2:]] == [("faustus", True)] and heard[2]["id"] == heard[1]["id"]


def test_what_systemd_or_a_person_is_doing_is_left_alone(house, step, world):
    step(2)
    world.home["units"] = {"hermes": {"state": "activating", "sub": "auto-restart", "health": None, "result": "exit-code"}}
    step(1)
    assert "mended" not in world.home
    world.home["units"] = {"hermes": {"state": "inactive", "sub": "dead", "health": None, "result": "success"}}
    step(10)
    assert "mended" not in world.home                       # stopped in order: twenty minutes of courtesy
    step(15)
    assert ("spark3", "restart", "hermes") in world.home["mended"]
    world.home["mended"] = []
    world.home["units"] = {"hermes": {"state": "inactive", "sub": "dead", "health": None, "enabled": "disabled"}}
    step(40)
    assert world.home["mended"] == []                       # moved to another machine


def test_a_service_that_falls_again_and_again_rests_before_the_next_start(house, step, world):
    step(2)
    for n in range(1, 6):
        world.home["units"] = {"hermes": {"restarts": 3 * n, "state": "activating", "sub": "auto-restart", "health": None, "result": "oom-kill", "why": {"cause": "memory", "last": "Killed process"}}}
        step(1)
    did = [w for _, w, _ in world.home["mended"]]
    assert did[:3] == ["memory", "stop", "restart"]


def test_a_damaged_database_is_not_restarted_but_offers_the_copy(house, step, world, monkeypatch):
    monkeypatch.setattr(house, "copy_list", lambda fresh=False: {"copies": [{"app": "hermes", "stamp": "20261221-0430", "made": house.clock() - 9 * 3600, "proof": {"ok": True}, "bad": []}]})
    step(2)
    world.home["units"] = {"hermes": {"state": "failed", "sub": "failed", "health": None, "result": "exit-code", "why": {"cause": "damaged", "last": "sqlite3.DatabaseError: database disk image is malformed"}}}
    step(3)
    assert "mended" not in world.home
    note = house.status()["notices"][0]
    assert note["actions"][0]["id"] == "restore" and "dañada" in note["body"]["es"]


# ---------------------------------------------------------------------------------------------- the model
@pytest.mark.parametrize("mood, words", [("garbage", "escribir sin sentido"), ("silent", "colgado")])
def test_a_model_that_answers_badly_is_loaded_again(house, step, model, world, mood, words):
    world.mood = mood
    house.doctor.working = lambda *a, **k: False             # its counters do not move either
    before = len(world.jobs)
    original = house._load

    def load(name):
        world.mood = ""
        return original(name)

    house._load = load
    step(14)
    assert len(world.jobs) > before and kinds(house) == [("model", True)]
    assert words in house.line()["text"]["es"] and world.pushes == []


def test_a_model_that_does_not_come_back_ends_in_one_notice(house, step, model, world, services):
    world.mood = "garbage"
    loads = []
    house._load = lambda name: loads.append(name) or (_ for _ in ()).throw(RuntimeError("no"))
    step(90)
    assert len(loads) == 3 and len(world.pushes) == 1
    assert world.pushes[0]["title"] == "El modelo no vuelve" and [a["action"] for a in world.pushes[0]["actions"]] == ["reload", "leave"]


def test_a_queue_that_hangs_is_restarted_and_then_the_app(house, step, model, world, services, monkeypatch):
    """The model answers and the address everybody takes to it does not: that is another trouble, with its own cure."""
    from types import SimpleNamespace
    did, stuck, quiz = [], [True], world.quiz
    monkeypatch.setattr(services, "modelq", SimpleNamespace(listening=True, port=8887, error="", start=lambda: did.append("start"), stop=lambda: did.append("stop"), wait_up=lambda t: True,
                                                            catalog=services.modelq.catalog))
    house.doctor.asker = lambda url, name, headers=None: quiz(url, name) if not headers else {"kind": "silent", "error": "no word"} if stuck[0] else {"kind": "ok"}
    step(14)
    assert did == ["stop", "start"] and world.home["mended"][-1] == ("spark3", "restart", "prometheus")
    assert not any(r.get("tries") for r in house.data["log"] if r["kind"] == "model") and "model" not in house.data["troubles"]
    step(6)
    assert [p["title"] for p in world.pushes] == ["Las apps no llegan al modelo"] and "Reiniciar la cola" == world.pushes[0]["actions"][0]["title"]
    stuck[0] = False
    step(4)
    assert house.status()["notices"] == [] and ("queue", True) in kinds(house) and "atascó" in house.line()["text"]["es"]


def test_a_busy_model_is_not_a_hung_one(world):
    page = {"gen": 0}

    def metrics(url, timeout):
        page["gen"] += 500
        return 200, f'vllm:generation_tokens_total{{model_name="m"}} {page["gen"]}\nvllm:num_requests_running{{model_name="m"}} 16\n'

    silent = lambda *a, **k: {"kind": "silent", "error": "timed out"}  # noqa: E731
    assert Doctor(metrics, asker=silent, sleep=lambda s: None).look("http://x/v1", "m")["state"] == "busy"
    still = lambda url, timeout: (200, 'vllm:generation_tokens_total{model_name="m"} 7\nvllm:num_requests_running{model_name="m"} 16\n')  # noqa: E731
    seen = Doctor(still, asker=silent, sleep=lambda s: None).look("http://x/v1", "m")
    assert seen["state"] == "bad" and seen["kind"] == "silent" and len(seen["asks"]) == 3


def test_one_wrong_sum_is_forgiven_and_nonsense_is_told_apart():
    answers = iter(["wrong", "ok"])
    assert Doctor(lambda *a: (0, ""), asker=lambda *a, **k: {"kind": next(answers)}, sleep=lambda s: None).look("u", "m")["state"] == "ok"
    assert judge("El resultado es 85.", "", "85") == "ok" and judge("185", "", "85") == "wrong"
    assert judge("", "", "85") == "garbage" and judge("the the the " * 20, "", "85") == "garbage"
    assert not readable("\ufffd\u25a1\u2593\ufffd" * 20) and readable("Primero sumo 48 y 37, que son 85, y lo compruebo restando 37 a 85.")
    assert readable("结果是八十五。" * 1) and not readable("ab" * 60)


def test_unloading_it_or_opening_the_workshop_is_what_somebody_wanted(house, step, model, world, services):
    services.workshop.open(["spark1", "spark2", "spark3"])
    services.workshop.wait(20)
    asked = len(world.asked)
    step(30)
    assert len(world.asked) == asked and house.status()["notices"] == [] and house.status()["model"]["state"] == "workshop"
    services.workshop.close()
    services.workshop.wait(20)
    step(3)
    assert house.data["wanted"]["recipe"] == model and house.status()["model"]["state"] == "ok"
    services.recipes.stop(model, wait=True)
    step(30)
    assert house.data["wanted"] is None and services.recipes.get(model)["state"] == "stopped" and world.pushes == []


# ---------------------------------------------------------------------------------------------- the machines
def test_a_power_cut_is_told_as_one_thing_and_the_model_comes_back(house, step, model, world, services, clock):
    for n in ("spark1", "spark2", "spark3"):
        world.power[n] = "off"
    world.serving.clear()                                    # nothing survives in memory
    step(6)
    assert world.wol                                         # it tried to wake them
    for n in ("spark1", "spark2", "spark3"):
        world.power.pop(n)
        world.home.setdefault("booted", {})[n] = time.time()
    step(12)
    assert services.recipes.get(model)["state"] == "running" and model in world.serving
    line = house.line()["text"]["es"]
    assert line.startswith("Se fue la luz") and "se apagó" not in line and "colg" not in line, line
    assert house.status()["notices"] == []


def test_a_spark_that_does_not_wake_needs_a_person(house, step, world):
    step(1)
    world.power["spark2"] = "off"
    step(30)
    assert len(world.wol) >= 3 and [p["title"] for p in world.pushes] == ["La Spark2 no responde"]
    assert "pulsar su botón" in world.pushes[0]["body"]
    world.power.pop("spark2")
    step(3)
    assert world.pushes[-1]["title"] == "Arreglado"


def test_heat_the_brake_cannot_hold_makes_the_model_rest(house, step, model, world, services, clock):
    world.home["cool"] = {"spark1": {"level": 4, "board_c": 96.4, "gpu_c": 88, "clocks": True, "alive": True, "last": None, "paused": 0}}
    loaded = []
    original = services.recipes.stop

    def stop(name, wait=True):
        loaded.append("stop")
        world.home["cool"] = {}
        clock.t += 600
        return original(name, wait=wait)

    services.recipes.stop = stop
    step(16)
    assert loaded == ["stop"] and services.recipes.get(model)["state"] == "running" and world.pushes == []
    assert "llegó a 96 °C" in house.line()["text"]["es"]


def test_a_disk_that_fills_is_cleaned_first_and_told_only_if_that_is_not_enough(house, step, world):
    step(1)
    world.home["free"] = {"spark3": 0.08 * 4e12}
    step(4)
    assert ("spark3", "clean", "") in world.home["mended"] and world.pushes == []
    world.home["free"] = {"spark3": 15e9}
    step(3, 86400)
    step(30)
    assert [p["title"] for p in world.pushes] == ["A la Spark3 le quedan 15 GB de disco"]


def test_days_left_come_from_the_pace_of_the_last_days():
    past = [[h * 3600, 1e12 - h * 2e9] for h in range(72)]
    assert checks.Checks.days_left(past) == pytest.approx((1e12 - 71 * 2e9) / 48e9, rel=0.02)
    assert checks.Checks.days_left([[h * 3600, 1e12] for h in range(72)]) is None


def test_without_internet_the_notice_waits_and_arrives(house, step, world):
    step(2)
    world.home.update(net=False, units={"hermes": {"health": {"code": 503, "ms": 5}}}, stubborn=True)
    step(40)
    assert world.pushes == [] and house.status()["notices"][0]["way"] == "offline"
    world.home.pop("net")
    step(8)
    assert [p["title"] for p in world.pushes] == ["Hermes no funciona"]
    assert ("net", True) in kinds(house)


def test_the_private_address_and_what_expires(house, step, world, clock):
    world.home["door"] = {"state": "Stopped", "online": False}
    step(14)
    assert ("spark3", "door", "") in world.home["mended"] and world.pushes == []
    world.home["door"] = {"expires": clock.t + 12 * 86400}
    step(8)
    assert "caduca en 12 días" in world.pushes[0]["title"] and world.pushes[0]["actions"][0]["url"].startswith("https://login.tailscale.com")


def test_while_somebody_works_nothing_is_touched(house, step, world):
    step(2)
    house.hold(60, "actualizando")
    world.home.update(units={"hermes": {"health": {"code": 503, "ms": 5}}})
    step(20)
    assert "mended" not in world.home and house.status()["hold"]["why"] == "actualizando"
    house.hold(0)
    step(4)
    assert ("spark3", "restart", "hermes") in world.home["mended"]


def test_the_line_of_the_day_goes_once_and_only_when_away(house, step, world, services, clock):
    services.settings.update({"house_report": "away", "house_report_at": "00:01", "house_mode": "home"})
    step(2)
    house.data["report"]["at"] = clock.t - 2 * 86400
    step(3)
    assert world.pushes == []
    services.settings.update({"house_mode": "away"})
    step(5)
    assert len(world.pushes) == 1 and world.pushes[0]["title"].startswith("Las Sparks, ") and world.pushes[0]["urgency"] == "normal"


def test_the_troubles_survive_a_restart_of_the_app(house, step, world, services, tmp_path, clock):
    step(2)
    world.home.update(units={"hermes": {"health": {"code": 503, "ms": 5}}}, stubborn=True)
    step(12)
    tries = house.data["troubles"]["app:spark3/hermes"]["tries"]
    house.close()
    again = House(services, house.path, clock=clock, sleep=lambda s: None, asker=world.quiz, sender=world.phone, hub=None, here="spark-spark3")
    assert tries >= 1 and again.data["troubles"]["app:spark3/hermes"]["tries"] == tries
    json.loads(house.path.read_text(encoding="utf-8"))
    again.close()


def test_the_list_before_leaving(house, step, model, world, call, services):
    step(2)
    house._look(house.clock())
    rows = {r["id"]: r for r in house.ready()["rows"]}
    assert rows["sparks"]["ok"] and rows["model"]["ok"] and rows["apps"]["ok"] and rows["door"]["ok"] and rows["phone-net"]["ok"] and rows["brake"]["ok"]
    assert rows["phone"]["ok"] is None and rows["phone"]["act"] == "phone_test" and rows["lookouts"]["ok"] is False
    house.phone_test()
    key = world.pushes[-1]["url"].split("prueba=")[1]
    assert house.phone_seen("otra")["ok"] is False and house.phone_seen(key)["ok"]
    assert {r["id"]: r for r in house.ready()["rows"]}["phone"]["ok"] is True


def test_the_tools_and_routes(client, call):
    assert {"house_status", "house_act", "house_ready", "house_restore"} <= {t["name"] for t in client.get("/api/agent/tools", headers={"Authorization": "Bearer " + client.app.state.services.token}).json()["tools"]}
    assert call("house_status")["watching"] is True and client.get("/api/house").json()["mode"] == "auto"
    assert call("house_restore", {"app": "faustus"}, status=400)["code"] == "confirm_required"
    assert call("settings_set", {"house_gpu_cap": {"spark1": 2200}, "house_report_at": "08:15"})["house_gpu_cap"] == {"spark1": 2200}
    assert call("settings_set", {"house_report_at": "25:00"}, status=400)["code"] == "invalid"
    page = client.get("/vigilancia")
    assert page.status_code == 200 and "/house/ui.js" in page.text
    assert client.get("/house/ui.js").status_code == 200 and client.get("/house/hoard-theme.css").status_code == 200
    assert client.get("/house/%2e%2e/%2e%2e/config.py").status_code == 404 and client.get("/house/nada.css").status_code == 404


def test_the_buttons_of_the_page(house, step, model, world, call, services, monkeypatch):
    """The same handlers the tools call, on the house of the app."""
    monkeypatch.setattr(services, "house", house)
    step(2)
    assert call("house_hold", {"minutes": 5, "why": "prueba"})["hold"]["why"] == "prueba"
    assert call("house_hold", {"minutes": 0})["hold"] is None
    assert call("house_ready")["left"] >= 1
    assert call("house_act", {"notice": "nada", "action": "done"}, status=404)["code"] == "not_found"
    test = call("house_phone_test")
    assert test["ok"] and call("house_phone_seen", {"key": world.pushes[-1]["url"].split("prueba=")[1]})["ok"]
    assert call("house_reload_model") == {"ok": True} and world.asked[-1] == "ok"
    assert call("house_copies")["copies"] == []
    assert call("house_boot_copy", {"app": "hermes"}, status=404)["code"] == "not_found"
    monkeypatch.setattr(house.copies, "run", lambda **k: {"at": house.clock(), "ok": True, "keeper": "spark2", "seconds": 1, "apps": [{"app": a, "title": a, "ok": True} for a in ("faustus", "hermes", "prometheus")]})
    assert call("house_copy_now")["kind"] == "copy-night"
    end = time.monotonic() + 10
    while "copy" in house._busy and time.monotonic() < end:
        time.sleep(0.01)
    assert house.status()["copy"]["good"] and house.status()["copy"]["keeper"] == "Spark2"


def test_what_is_left_on_each_spark(house, step, world, call, services, monkeypatch):
    monkeypatch.setattr(services, "house", house)
    services.settings.update({"house_gpu_cap": {"spark1": 2000}})
    step(2)
    left = {}
    for n in services.cluster.enabled():
        original = n.transport.run

        def run(command, *, timeout=30.0, stdin=None, original=original, node=n.id):
            if "prometheus-house" not in command:
                return original(command, timeout=timeout, stdin=stdin)
            left.setdefault(node, []).append((command, stdin))
            return type(original("true"))(0, '{"ok": true}\n', "")

        monkeypatch.setattr(n.transport, "run", run)
    res = call("house_install")
    assert res["ok"] and res["brakes"] == ["spark1", "spark2", "spark3"] and res["lookouts"] == ["spark3", "spark1", "spark2"]
    sent = {node: {c.split(".new &&")[0].rsplit("/", 1)[1]: json.loads(text) for c, text in rows if text and c.split(".new &&")[0].endswith(".json")} for node, rows in left.items()}
    assert sent["spark1"]["cool.json"]["ceiling_mhz"] == 2000 and sent["spark2"]["cool.json"]["ceiling_mhz"] == 2200
    assert [sent[n]["lookout.json"]["role"] for n in ("spark3", "spark1", "spark2")] == ["near", "far", "far"]
    assert [sent[n]["lookout.json"]["order"] for n in ("spark1", "spark2")] == [1, 2] and sent["spark1"]["lookout.json"]["hosts"]
    call("settings_set", {"house_brake": False})
    left.clear()
    res = call("house_install")
    assert res["ok"] and res["brakes"] == [] and len(res["lookouts"]) == 3 and all(any("cool.py --off" in c for c, _ in left[n]) for n in left)
    assert next(r for r in house.ready()["rows"] if r["id"] == "brake")["ok"] is None
    call("settings_set", {"house_brake": True})
    assert call("house_install")["brakes"] == ["spark1", "spark2", "spark3"]
    assert call("house_uninstall") == {"ok": True} and house.data["lookouts"] == [] and any("--off" in c for c, _ in left["spark2"])
