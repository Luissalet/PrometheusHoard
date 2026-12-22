"""Answers on the model's port while the model is unloaded: ``python3 doorbell.py PORT FOLDER``.

Without it a program that asks for the model gets a refused connection and nobody knows it was needed. The doorbell says the model is
unloaded and when it is expected back (503 with ``Retry-After`` and an error a chat client can show) and counts who asked, without
keeping what they said. ``FOLDER/message.json`` is the text; ``FOLDER/doorbell.json`` what it has seen."""
import http.server
import json
import os
import sys
import threading
import time

PORT, FOLDER = int(sys.argv[1]), sys.argv[2]
STATE = {"pid": os.getpid(), "port": PORT, "since": time.time(), "asked": 0, "last": None, "who": {}}
LOCK = threading.Lock()


def save():
    path = os.path.join(FOLDER, "doorbell.json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(STATE, fh, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def message():
    try:
        with open(os.path.join(FOLDER, "message.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


class Bell(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def answer(self):
        text = message()
        back = float(text.get("back") or 0)
        wait = int(max(30, back - time.time())) if back else 300
        body = json.dumps({"error": {"message": text.get("text") or "The model is unloaded: the Sparks are in workshop mode.",
                                     "type": "model_unloaded", "code": "model_unloaded", "back_at": back or None}}, ensure_ascii=False).encode("utf-8")
        self.send_response(503)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Retry-After", str(wait))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        self.answer()

    def do_POST(self):
        size = min(int(self.headers.get("Content-Length") or 0), 64 * 2**20)
        while size > 0:
            chunk = self.rfile.read(min(size, 2**20))
            if not chunk:
                break
            size -= len(chunk)
        now, agent = time.time(), str(self.headers.get("User-Agent") or "")[:80]
        who = self.client_address[0]
        origin = str(self.headers.get("X-Hoard-Origin") or "")[:40]
        with LOCK:
            STATE["asked"] += 1
            STATE["last"] = {"t": now, "from": who, "agent": agent, "path": self.path[:120], "origin": origin}
            row = STATE["who"].setdefault(who, {"n": 0, "agent": agent})
            row.update(n=row["n"] + 1, last=now, agent=agent)
            save()
        self.answer()


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


server = Server(("0.0.0.0", PORT), Bell)
save()
server.serve_forever()
