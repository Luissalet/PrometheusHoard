"""A service with two doors (its page and a socket of its own) is asked at the one that says it is the app, whatever was learnt before."""

import http.server
import json
import os
import threading
from pathlib import Path

import pytest

import prometheus_hoard

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the helper runs on a Spark")


@pytest.fixture
def doors():
    """Two servers: a socket's door, which only knows how to say 426, and the app."""
    up = []

    def serve(code, body):
        class Say(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Say)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        up.append(srv)
        return srv.server_address[1]

    yield serve(426, b"Failed to open a WebSocket connection"), serve(200, json.dumps({"status": "healthy"}).encode())
    for srv in up:
        srv.shutdown()


@pytest.fixture
def helper(monkeypatch, doors):
    source = (Path(prometheus_hoard.__file__).parent / "remote" / "house.py").read_text(encoding="utf-8")
    space = {"__name__": "house_helper"}
    monkeypatch.setattr("sys.argv", ["house"])
    exec(compile(source[:source.rindex("\ntry:\n    print(")], "house.py", "exec"), space)  # noqa: S102 - our own file, without its last lines, which run it
    row = {"title": "Faustus", "state": "active", "sub": "running", "restarts": 0, "since": 1.0, "cgroup": "/x"}
    space["units"] = lambda: {"faustus": dict(row)}
    space["ports_of"] = lambda cgroup: sorted(doors)
    return space


@pytest.mark.parametrize("known", ["nothing", "the socket", "the app", "a port that is gone"])
def test_the_app_is_found_whatever_was_remembered(helper, doors, known):
    socket, app = doors
    port = {"nothing": None, "the socket": socket, "the app": app, "a port that is gone": 1}[known]
    got = helper["services"]({"faustus": {"port": port}} if port else {}, False)[0]
    assert (got["port"], got["health"]["code"]) == (app, 200)


def test_a_service_that_only_has_the_socket_up_says_so(helper, doors):
    helper["ports_of"] = lambda cgroup: [doors[0]]
    got = helper["services"]({"faustus": {"port": doors[1]}}, False)[0]
    assert got["health"]["code"] == 426
