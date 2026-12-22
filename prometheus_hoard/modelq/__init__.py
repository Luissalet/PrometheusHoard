"""One line in front of the language model for the whole family. ``ModelQueue`` is what the rest of Prometheus sees of it.

``classes`` who asks and how much it can wait · ``rates`` how long the model takes · ``line`` who goes in and who steps aside · ``answer`` one
answer while it is being written · ``ledger`` what each one spends · ``gate`` all of it together · ``door`` its HTTP side."""

from __future__ import annotations

import asyncio
import logging
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

from .door import Door
from .gate import Gate, free_port
from .ledger import Ledger
from .line import PACES, Limits

log = logging.getLogger("prometheus.modelq")
__all__ = ["ModelQueue", "Gate", "Door", "Ledger", "Limits", "PACES"]


def is_here(host: str) -> bool:
    """Whether an address is one of this machine's."""
    if host in ("localhost", "127.0.0.1", "::1", ""):
        return True
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((host, 0))
        return True
    except OSError:
        return False


class ModelQueue:
    """The gate on its own thread, with its own server. Everything here can be called from any thread."""

    def __init__(self, path: Path, state: Callable[[], dict[str, Any]], settings: Any, *, names: Callable[[], Mapping[str, str]] = dict,
                 emit: Optional[Callable[[str, dict[str, Any]], None]] = None, need: Optional[Callable[[str, str, bool], Any]] = None, transport: Any = None):
        self.path, self.state, self.settings, self.names, self.emit, self.need, self.transport = Path(path), state, settings, names, emit, need, transport
        self.gate: Optional[Gate] = None
        self.door: Optional[Door] = None
        self.port = 0
        self.host = ""
        self.listening = False
        self.error = ""
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._server: Any = None
        self._stop = threading.Event()
        self._up = threading.Event()

    # ------------------------------------------------------------------ life
    def start(self) -> None:
        if (self._thread and self._thread.is_alive()) or not self.settings["queue_enabled"]:
            return
        self._stop.clear()
        self._up.clear()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="prometheus-modelq", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=8)
            self._thread = None

    def settings_changed(self) -> None:
        """What was changed in the settings counts from now on, without losing any answer unless the address itself is another."""
        running = bool(self._thread and self._thread.is_alive())
        if not self.settings["queue_enabled"]:
            return self.stop()
        if running and self.listening and self.port != self.settings["queue_port"]:
            self.stop()
            running = False
        if not running:
            return self.start()
        gate, limits = self.gate, self.limits()
        if gate is not None:
            limits.slots = gate.line.limits.slots
            gate.line.limits = limits

    def limits(self) -> Limits:
        limits = Limits()
        for key in ("person", "sight", "sight_busy", "around", "alone"):
            value = (self.settings["queue_limits"] or {}).get(key)
            if isinstance(value, int) and 1 <= value <= 256:
                setattr(limits, key, value)
        return limits

    async def _main(self) -> None:
        import uvicorn

        ledger = Ledger(self.path)
        self.gate = Gate(ledger, state=self.state, names=self.names, limits=self.limits(), emit=self.emit, need=self.need, transport=self.transport)
        self.door = Door(self.gate)
        self._loop = asyncio.get_running_loop()
        try:
            await self.gate.start()
            while not self._stop.is_set():
                host = self.settings["queue_host"] or ("0.0.0.0" if self._beside_the_model() else "127.0.0.1")
                port = self.settings["queue_port"]
                if not free_port(host, port):
                    self.error = f"port {port} is taken"
                    self._up.set()
                    await asyncio.sleep(3)
                    continue
                config = uvicorn.Config(self.door, host=host, port=port, log_level="warning", access_log=False, lifespan="off", timeout_keep_alive=75,
                                        h11_max_incomplete_event_size=64 * 1024, timeout_graceful_shutdown=2)
                self._server = uvicorn.Server(config)
                self.port, self.host, self.error = port, host, ""
                serving = asyncio.ensure_future(self._server.serve())
                while not self._server.started and not serving.done():
                    await asyncio.sleep(0.02)
                self.listening = not serving.done()
                self._up.set()
                while not serving.done():
                    await asyncio.wait({serving}, timeout=2.0)
                    if self._shut_in() and not self.gate.works:
                        self._server.should_exit = True             # it opened for this machine alone, not knowing yet that the model is here
                        break
                await serving
                self.listening = False
                if not self._stop.is_set():
                    await asyncio.sleep(0.2)
        except Exception as exc:  # noqa: BLE001 - without the queue, everybody goes straight to the model
            log.exception("model queue")
            self.error = str(exc)[:200]
        finally:
            self.listening = False
            self._up.set()
            await self.gate.close()
            await asyncio.to_thread(ledger.close)
            self._loop = None

    def wait_up(self, timeout: float = 10.0) -> bool:
        self._up.wait(timeout)
        return self.listening

    # ------------------------------------------------------------------ where it is
    def _model_host(self) -> str:
        gate = self.gate
        target = (gate.targets[0] if gate and gate.targets else gate._last_target if gate else None) or {}
        return urlsplit(target.get("base_url") or "").hostname or ""

    def _beside_the_model(self) -> bool:
        host = self._model_host()
        return bool(host) and host not in ("127.0.0.1", "localhost") and is_here(host)

    def _shut_in(self) -> bool:
        """Listening only for this machine with the model in it: nobody else could come in."""
        return self.host == "127.0.0.1" and not self.settings["queue_host"] and self._beside_the_model()

    def address(self, base_url: str = "") -> str:
        """The door's own address for whoever would have used that one."""
        public = str(self.settings["queue_public_url"] or "").rstrip("/")
        if public:
            return public if public.endswith("/v1") else public + "/v1"
        host = urlsplit(base_url).hostname or self._model_host()
        return f"http://{host if host and is_here(host) else '127.0.0.1'}:{self.port or self.settings['queue_port']}/v1"

    def catalog(self, cat: dict[str, Any]) -> dict[str, Any]:
        """The list of servers with the door in front of the model of the house. Without the door, as it was."""
        if not self.listening or self._shut_in():
            return cat
        gate = self.gate
        if gate is not None and gate.model():               # also with nothing loaded: whoever can wait has where to, and the rest are told until when
            cat = {**cat, "queue": {"base_url": self.address(), "models": [gate.model()], "recipe": (gate._last_target or {}).get("key") or "", "ready": gate.ready,
                                    "why": gate.why or None, "back_at": gate.back_at}}
        chat = next((e for e in cat["endpoints"] if e.get("recipe") == (cat.get("chat") or {}).get("first")), None) \
            or next((e for e in cat["endpoints"] if (e.get("kind") or "chat") == "chat"), None)
        if chat is None:
            return cat
        door = {**chat, "base_url": self.address(chat["base_url"]), "direct_url": chat["base_url"], "queue": True}
        return {**cat, "endpoints": [door if e is chat else e for e in cat["endpoints"]]}

    # ------------------------------------------------------------------ asking it things
    def _run(self, make: Callable[[], Any], timeout: float = 10.0) -> Any:
        loop = self._loop
        if loop is None or self.gate is None:
            raise RuntimeError(self.error or "the model queue is off")
        return asyncio.run_coroutine_threadsafe(make(), loop).result(timeout)

    def queue(self) -> dict[str, Any]:
        if self._loop is None or self.gate is None:
            return {"ok": False, "state": "off", "error": self.error or "off", "running": [], "waiting": [], "paused": []}
        out = self._run(self.gate.queue)
        out["url"] = self.address() if self.listening else None
        out["error"] = self.error or None
        return out

    def spend(self, days: int = 1, app: str = "") -> dict[str, Any]:
        return self.gate.ledger.spend(days, app) if self.gate else {"ok": False, "rows": [], "total": {}}

    def recent(self, limit: int = 50, app: str = "") -> list[dict[str, Any]]:
        return self.gate.ledger.recent(limit, app) if self.gate else []

    def do(self, what: str, args: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self._run(lambda: self.door.do(what, args)) if self.door else (503, {"ok": False, "error": "off"})

    def users(self, recent_s: float = 600.0) -> list[dict[str, Any]]:
        """Who is using the model or has just used it, by the name of the app."""
        if self.gate is None:
            return []
        now = time.time()
        out: dict[str, dict[str, Any]] = {}
        for r in self.recent(200):
            if now - r["t"] > recent_s:
                break
            row = out.setdefault(r["app"], {"app": r["app"], "last": r["t"], "calls": 0, "tasks": []})
            row["calls"] += 1
            if r["task"] not in row["tasks"]:
                row["tasks"].append(r["task"])
        return sorted(out.values(), key=lambda r: -r["last"])
