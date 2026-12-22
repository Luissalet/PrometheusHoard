"""While Faustus and Hermes are handed to another Spark, the house of this one does not start them again: they are stopped on purpose."""

import http.server
import json
import os
import sys
import threading
import types
from pathlib import Path

import pytest

if os.name == "nt":
    pytest.skip("the post runs on the Sparks", allow_module_level=True)

import prometheus_hoard


@pytest.fixture
def house():
    asked = []

    class Say(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Say)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], asked
    srv.shutdown()


@pytest.fixture
def mover(house, monkeypatch):
    for folder in ("remote", "relay"):
        monkeypatch.syspath_prepend(str(Path(prometheus_hoard.__file__).parent / folder))
    monkeypatch.setattr(sys, "argv", ["post"])
    import carry
    port, asked = house
    order = []
    hands = types.SimpleNamespace(stop=lambda app: order.append(("stop", len(asked))) or False, wanted=lambda app: True)
    post = types.SimpleNamespace(conf={"apps": [{"id": "faustus"}], "house_port": port}, term={"n": 1}, hands=hands, phase="", owe=False, log=lambda line: None, flows={})
    return carry.Mover(post), asked, order


def test_the_house_is_told_before_anything_stops_and_again_if_it_stays(mover):
    m, asked, order = mover
    with pytest.raises(RuntimeError, match="did not stop"):
        m.move("Spark1")
    said = [(x["name"], x["arguments"]["minutes"]) for x in asked]
    assert said == [("house_hold", 30), ("house_hold", 0)] and order == [("stop", 1)] and m.post.owe


def test_a_hold_that_goes_on_is_not_repeated_every_round(mover):
    m, asked, _ = mover
    m.hold(), m.hold()
    assert len(asked) == 1
    m.hold(0, now=True), m.hold()
    assert [x["arguments"]["minutes"] for x in asked] == [30, 0, 30]
