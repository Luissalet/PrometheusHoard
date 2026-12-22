"""Putting the relay on the Sparks from the app: folders play the Sparks, and the programs left there are the ones that run."""

import os
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest

from prometheus_hoard.agent_tools import TOOLS_BY_NAME
from prometheus_hoard.errors import SparkError
from prometheus_hoard.relay.desk import Relay
from tests.test_house_copies import LocalTransport

pytestmark = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="what it runs is made for the Sparks")
PORT = 30880
SYSTEMCTL = '#!/bin/sh\necho "$@" >> "$HOME/systemctl.log"\ncase "$2" in is-enabled) echo enabled;; is-active) cat "$HOME/active" 2>/dev/null || echo inactive;; start) echo active > "$HOME/active";; stop) echo inactive > "$HOME/active";; esac\n'
CRONTAB = '#!/bin/sh\n[ "$1" = -l ] && { cat "$HOME/cron" 2>/dev/null; exit 0; }\ncat > "$HOME/cron"\n'


class Transport(LocalTransport):
    def target(self):
        return {"user": "me", "hostname": "127.0.0.1"}


@pytest.fixture
def sparks(tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, text in (("systemctl", SYSTEMCTL), ("crontab", CRONTAB)):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    nodes = {}
    for i, n in enumerate(("uno", "dos", "tres", "cuatro")):
        home = tmp_path / n
        (home / "stack" / "faustus" / "data").mkdir(parents=True)
        (home / "stack" / "faustus" / "data" / "app.db").write_bytes(b"")
        t = Transport(home)
        t.env["PATH"] = f"{tools}:{t.env['PATH']}"
        nodes[n] = SimpleNamespace(id=n, conf={"name": n.capitalize()}, transport=t, online=True, api_host=lambda: "127.0.0.1", metrics={"disks": [{"free": 10**12 * (4 - i)}]})
    app = {"id": "faustus", "enabled": "enabled", "folder": str(tmp_path / "tres" / "stack" / "faustus"), "port": 7000, "cmd": ["venv/bin/python", "server_runtime.py"], "env": {"A": "1"}}
    looks = {"tres": {"services": [app, {"id": "prometheus", "enabled": "enabled", "folder": "x", "cmd": ["y"]}]}}
    house = SimpleNamespace(looks=looks, lang=lambda: "es", url=lambda: "https://tres.example.ts.net:5205/vigilancia", phone=SimpleNamespace(keys=lambda: {"vapid": {}, "phones": []}))
    cluster = SimpleNamespace(node=lambda ref: nodes[ref.lower()], enabled=lambda: list(nodes.values()))
    yield SimpleNamespace(services=SimpleNamespace(house=house, cluster=cluster), nodes=nodes, base=tmp_path)
    for n in nodes:
        pid = tmp_path / n / ".local/share/prometheus-house/relay/post.pid"
        if pid.exists():
            subprocess.run(["kill", pid.read_text()], capture_output=True)


def test_install_leaves_everything_working_alone_and_uninstall_leaves_nothing(sparks, monkeypatch):
    relay = Relay(sparks.services, sparks.base / "relay.json")
    assert not relay.status()["installed"]
    with pytest.raises(SparkError):
        relay.move()
    plan = relay.plan()
    assert plan["home"] == "tres" and plan["stands"] == ["uno", "dos"] and plan["witnesses"] == ["cuatro"] and [a["id"] for a in plan["apps"]] == ["faustus"]
    real = relay.settings

    def settings(plan):                                      # one machine: every Spark on a port of its own
        out = real(plan)
        ports = {c["me"]: PORT + k for k, c in enumerate(out.values())}
        for c in out.values():
            c.update(port=ports[c["me"]], listen="127.0.0.1", ping=False, refusal=False, look_s=0.3, ssh=["false"], hands="units" if c["me"] == "Tres" else "own")
            for name, d in c["nodes"].items():
                d.update(hosts=[f"127.0.0.1:{ports[name]}"], knock=ports[name])
        return out
    monkeypatch.setattr(relay, "settings", settings)
    assert relay.install()["ok"]
    home = sparks.base / "tres"
    drop = (home / ".config/systemd/user/faustus.service.d/relay.conf").read_text()
    assert "ExecCondition" in drop and "%h/.local/share/prometheus-house/relay/post.py may-start %N" in drop and "daemon-reload" in (home / "systemctl.log").read_text()
    for n in ("uno", "dos", "tres", "cuatro"):
        place = sparks.base / n / ".local/share/prometheus-house"
        assert "post.py tick" in (sparks.base / n / "cron").read_text() and (place / "relay" / "relay.json").stat().st_mode & 0o777 == 0o600
        assert (place / "relevo").exists() == (n in ("uno", "dos"))
    end = time.time() + 15
    while time.time() < end and "start faustus" not in (home / ".local/share/prometheus-house/relay/post.log").read_text():
        time.sleep(0.2)
    assert (home / "active").read_text().strip() == "active"
    said = relay.status()
    assert said["holder"] == "Tres" and all(r["on"] for r in said["sparks"]) and "Aún no hay copia" in said["sentence"]["es"]
    calls = sparks.nodes["uno"].transport.run("$HOME/.local/share/prometheus-house/relevo off", stdin="{}")
    assert calls.rc == 1                                     # there is no copy here: whoever calls tells the phone
    pids = {n: (sparks.base / n / ".local/share/prometheus-house/relay/post.pid").read_text() for n in sparks.nodes}
    assert relay.install()["ok"]                             # again: refreshed, the apps do not notice
    assert all((sparks.base / n / ".local/share/prometheus-house/relay/post.pid").read_text() != p for n, p in pids.items())
    assert (home / "systemctl.log").read_text().count("start faustus") == 1
    assert relay.uninstall()["ok"]
    assert not (home / ".config/systemd/user/faustus.service.d/relay.conf").exists() and not relay.status()["installed"]
    for n in sparks.nodes:
        assert "post.py" not in (sparks.base / n / "cron").read_text() and not (sparks.base / n / ".local/share/prometheus-house/relevo").exists()


def test_what_it_says_in_one_line(sparks):
    at = {"n": 1, "holder": "Tres", "since": time.time()}
    row = {"id": "uno", "name": "Uno", "role": "stand", "on": True, "behind_s": 14}
    said = {"home": "tres", "home_name": "Tres", "term": at, "sparks": [row, {"id": "tres", "on": True, "role": "home", "name": "Tres"}]}
    assert Relay.sentence(said)["es"] == "Si se apaga la Tres, Faustus y Hermes siguen en la Uno a los 10 minutos, con todo hasta 14 s antes."
    said["term"] = {**at, "n": 2, "holder": "Uno"}
    assert "están en la Uno desde" in Relay.sentence(said)["es"] and "los traerá" in Relay.sentence(said)["es"]


def test_moving_asks_first():
    tool = TOOLS_BY_NAME["relay_move"]
    with pytest.raises(SparkError) as exc:
        tool.run(SimpleNamespace(), tool.input_model(to=""))
    assert exc.value.code == "confirm_required"


def test_an_address_of_their_own_only_for_the_sparks_in_line(sparks, monkeypatch):
    tool, relay = TOOLS_BY_NAME["relay_address"], Relay(sparks.services, sparks.base / "relay.json")
    with pytest.raises(SparkError) as exc:                   # nobody is in line yet
        tool.run(SimpleNamespace(relay=relay), tool.input_model())
    assert exc.value.code == "not_found"
    relay.data.update(home="tres", nodes={"uno": {"role": "stand", "name": "Uno"}, "dos": {"role": "stand", "name": "Dos"}, "tres": {"role": "home", "name": "Tres"}})
    asked, installed = [], []
    monkeypatch.setattr(relay, "install", lambda: installed.append(True))
    monkeypatch.setattr(relay, "_run", lambda node, what, timeout=60: asked.append((node.id, what)) or ({"open": "https://login.example/1"} if node.id == "uno" else {"error": "no network"}))
    said = tool.run(SimpleNamespace(relay=relay), tool.input_model())
    assert asked == [("uno", "address"), ("dos", "address")] and installed == [True]
    assert said == {"ok": False, "sparks": [{"spark": "uno", "name": "Uno", "open": "https://login.example/1"}, {"spark": "dos", "name": "Dos", "error": "no network"}]}


def test_the_demo_goes_away_and_comes_back(call):
    assert call("relay_status")["installed"] is False
    assert call("relay_install")["ok"]
    assert "Si se apaga la" in call("relay_status")["sentence"]["es"]
    assert call("relay_rehearse")["ok"]
    door = lambda: next(r for r in call("house_ready")["rows"] if r["id"] == "relay-door")       # noqa: E731
    assert door()["ok"] is False and door()["act"] == "relay_address" and "no podría abrir" in door()["text"]["es"]
    assert [s["open"][:22] for s in call("relay_address")["sparks"]] == ["https://login.example/"] * 2
    assert door()["ok"] and "Spark1" in door()["text"]["es"] and "act" not in door()
    call("relay_move", {"confirm": True})
    said = call("relay_status")
    assert said["holder"] != said["home_name"] and "desde las" in said["sentence"]["es"]
    call("relay_back")
    said = call("relay_status")
    assert said["holder"] == said["home_name"]
    call("relay_uninstall")


