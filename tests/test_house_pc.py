"""The PC somebody handles from far away: when it is not there, when it is not known, who is told, what wakes it and the orders its own watch takes."""

import pytest

from prometheus_hoard.errors import SparkError
from prometheus_hoard.house import pc as pc_module
from test_house import clock, house  # noqa: F401 - the fixtures of the house

URL = "https://desk.example.ts.net:5260"
CARDS = [{"name": "Wi-Fi", "mac": "02:00:00:00:00:01", "up": True, "ip": "192.0.2.40", "wifi": True, "wakes": False}]
CABLE = {"name": "Ethernet", "mac": "02:00:00:00:00:02", "up": True, "ip": "192.0.2.41", "wifi": False, "wakes": True}


class Paper:
    """The PC as the visit finds it."""

    def __init__(self):
        self.state, self.error, self.cards, self.visits = "ok", "", list(CARDS), []

    def __call__(self, url, said, line=False):
        self.visits.append((url, said, line))
        reply = {"ok": True, "error": "", "watch": {"alive": True, "parts": {}, "spare": False}, "proof": {"video": {"ms": 90}} if line else {}, "cards": self.cards, "orders_key": "k" * 64, "version": "1"}
        return {"state": self.state, "ms": 40 if self.state == "ok" else None, "error": self.error, "reply": reply if self.state == "ok" else {}, "line": True if line else None}


@pytest.fixture
def paper(house, services, world):  # noqa: F811
    p = house.pc_look = Paper()
    p.sent = []
    services.power.wol = lambda mac, where: p.sent.append((mac, where))
    services.settings.update({"house_pc_url": URL + "/"})
    return p


@pytest.fixture
def go(house, clock, services):  # noqa: F811
    import time

    def minutes(n=1):
        for _ in range(n):
            clock.t += 60
            services.cluster.probe_all()
            house.tick()
            end = time.monotonic() + 10
            while (house._pc_job or house._busy) and time.monotonic() < end:
                time.sleep(0.005)
            house._pc(clock.t)                              # what the visit found
        return house.status()["pc"]
    return minutes


def test_all_well(paper, go, house, world):  # noqa: F811
    seen = go(12)
    assert seen["state"] == "ok" and seen["line"] and seen["film"] == {"ms": 90} and seen["wakes"] == [] and seen["orders"]
    assert "key" not in seen and world.pushes == []
    films = [line for _, _, line in paper.visits]
    assert films[0] and 1 < sum(films) < 4                  # the whole proof is for now and then
    assert paper.visits[0][0] == URL and paper.visits[0][1]["orders"].endswith("/api/house/pc")


def test_one_missed_visit_is_nothing(paper, go, world, house):  # noqa: F811
    go(3)
    paper.state = "off"
    go(1)
    paper.state = "ok"
    go(8)
    assert world.pushes == [] and not [x for x in house.data["log"] if x["kind"] == "pc"]


def test_a_pc_that_goes_off_is_told_to_the_phone_once_and_when_it_is_back(paper, go, world, house):  # noqa: F811
    go(3)
    paper.state = "off"
    go(4)
    assert world.pushes == []                               # Windows may only be starting again
    go(30)
    assert [p["title"] for p in world.pushes] == ["El PC no responde"] and "Wi-Fi" in world.pushes[0]["body"] and paper.sent == []
    paper.state = "ok"
    go(2)
    assert [p["title"] for p in world.pushes] == ["El PC no responde", "Arreglado"] and "volvió en" in world.pushes[1]["body"]


def test_the_phone_is_told_also_with_the_hub_of_that_pc_around(paper, go, world, house):  # noqa: F811
    from types import SimpleNamespace
    told = []
    house.hub = SimpleNamespace(hub_available=lambda: True, notify=lambda *a, **k: told.append(a) or {"ok": True, "delivered": True})
    house.s.settings.update({"house_mode": "home"})
    go(3)
    paper.state, paper.error = "ill", "timed out"
    go(10)
    assert [p["title"] for p in world.pushes] == ["No se puede entrar en el PC"] and told == []
    assert [a["title"] for a in world.pushes[0]["actions"]] == ["Arrancarlo otra vez", "Reiniciar el PC"]


def test_without_network_here_nothing_is_said_of_the_pc(paper, go, world):
    go(3)
    paper.state = "lost"
    assert go(40)["state"] == "lost" and world.pushes == []


def test_with_a_cable_it_is_woken(paper, go, world, house):  # noqa: F811
    paper.cards = [CABLE, *CARDS]
    house.s.settings.update({"house_pc_wake_to": ["192.0.2.250"]})
    go(3)
    paper.state = "off"
    go(30)
    macs = {mac for mac, _ in paper.sent}
    assert macs == {CABLE["mac"]} and len(paper.sent) == 3   # now, after 4 and after 15 minutes; and every hour from then on
    assert paper.sent[0][1] == ("255.255.255.255", "192.0.2.255", "192.0.2.41", "192.0.2.40", "192.0.2.250")
    assert "intentado encender" in world.pushes[0]["body"] and world.pushes[0]["actions"][0]["title"] == "Encenderlo"
    assert house.pc_order("wake")["ok"] and len(paper.sent) == 4


def test_orders_are_signed_taken_once_and_forgotten(paper, go, house, clock):  # noqa: F811
    with pytest.raises(SparkError):
        house.pc_order("hand")                              # it has not given its key yet
    go(2)
    assert house.pc_beat({"parts": {"hand": {"ok": False, "detail": "x"}}}) == {"order": None}
    done = house.pc_order("hand")
    order = house.pc_beat({})["order"]
    assert done["heard"] and order["id"] == done["id"] and order["what"] == "hand" and order["sign"] == pc_module.sign("k" * 64, order)
    assert house.status()["pc"]["order"]["taken"]
    clock.t += 700
    assert house.pc_beat({})["order"] is None
    with pytest.raises(SparkError):
        house.pc_order("format c:")


def test_the_tools(paper, go, house, client):  # noqa: F811
    go(2)
    tool = lambda name, **a: client.post("/api/ui/call", json={"name": name, "arguments": a})  # noqa: E731
    assert tool("house_pc").status_code == 200 and tool("house_pc_order", what="restart").json()["code"] == "confirm_required"
    assert tool("house_pc", url="http://desk:5260").status_code == 400


def test_before_leaving(paper, go, house):  # noqa: F811
    go(2)
    house.pc_beat({})
    rows = {r["id"]: r for r in house.ready()["rows"]}
    assert rows["pc"]["ok"] and "vídeo en 90 ms" in rows["pc"]["text"]["es"] and rows["pc-watch"]["ok"] and rows["pc-wake"]["ok"] is None and rows["pc-notices"]["ok"]
    house.s.settings.update({"house_pc_url": ""})
    go(2)
    assert house.status()["pc"] is None and not [r for r in house.ready()["rows"] if r["id"].startswith("pc")]


def test_a_visit_says_what_it_finds(monkeypatch):
    monkeypatch.setattr(pc_module, "address", lambda host: "")
    monkeypatch.setattr(pc_module, "outside", lambda: False)
    assert pc_module.look(URL, {})["state"] == "lost"
    monkeypatch.setattr(pc_module, "outside", lambda: True)
    assert pc_module.look(URL, {})["state"] == "off"
    monkeypatch.setattr(pc_module, "address", lambda host: "192.0.2.1")
    monkeypatch.setattr(pc_module.socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError("refused")))
    monkeypatch.setattr(pc_module, "on_air", lambda ip: True)
    assert pc_module.look(URL, {}) | {"ms": None} == {"state": "ill", "ms": None, "error": "refused", "reply": {}, "line": None}
