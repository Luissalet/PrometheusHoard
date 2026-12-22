"""Measures the model queue: what a person waits with background work inside, with and without it, and how many at once the server takes well.

    python scripts/queue_bench.py --sim                                          the pretend server of the tests, with the times of the real one
    python scripts/queue_bench.py --url http://HOST:8887/v1 --direct http://HOST:8888/v1

The real run takes about six minutes and uses the model; it stops by itself if somebody else is using it (``--force`` goes on). It prints a table and
the limits it would set, and with ``--json FILE`` leaves the figures. Nothing is changed: the limits are the setting ``queue_limits``."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

import httpx

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent.parent / "tests")]
SIM = False
MODEL = ""
FILLER = ("La nave avanzaba despacio entre los bloques de hielo y nadie en cubierta hablaba. ", "El inventario de la semana recoge entradas, salidas y diferencias por almacén. ",
          "Each reading was written down twice, once in the log and once on the wall. ", "Si el valor supera el umbral se repite la medida antes de avisar. ")


def prompt(kind: str, tokens: int, out: int, seed: int) -> str:
    """A text of about that many tokens that no other request shares, asking for about that many back."""
    head = f"[{kind} {seed} {time.time_ns() % 10**9}] "
    body = "".join(FILLER[(i + seed) % len(FILLER)] for i in range(max(0, tokens // 19)))
    ask = f" think={out // 3} write={out - out // 3}" if SIM else f"\nCon lo anterior como ambiente, escribe un texto de unas {int(out * 0.6)} palabras. No lo resumas ni lo expliques."
    return head + body + ask


class Shot(threading.Thread):
    """One request read as it arrives."""

    def __init__(self, base: str, text: str, *, out: int, head: Optional[dict[str, str]] = None):
        super().__init__(daemon=True)
        self.base, self.text, self.out, self.head = base, text, out, head or {}
        self.first: Optional[float] = None
        self.end: Optional[float] = None
        self.tokens = 0
        self.error = ""
        self.notes: list[dict[str, Any]] = []
        self.halt = threading.Event()
        self.t0 = 0.0
        self.said = ""

    def run(self) -> None:
        self.t0 = time.monotonic()
        body = {"model": MODEL, "messages": [{"role": "user", "content": self.text}], "stream": True, "stream_options": {"include_usage": True, "continuous_usage_stats": True},
                "max_tokens": self.out, "temperature": 0.7}
        try:
            with httpx.stream("POST", self.base + "/chat/completions", json=body, headers=self.head, timeout=httpx.Timeout(900, connect=5), trust_env=False) as r:
                if r.status_code >= 400:
                    self.error = f"HTTP {r.status_code}: {r.read()[:200]!r}"
                    return
                for line in r.iter_lines():
                    if self.halt.is_set():
                        return
                    if line.startswith(": hoard "):
                        self.notes.append(json.loads(line[8:]))
                    if not line.startswith("data: {"):
                        continue
                    chunk = json.loads(line[6:])
                    if chunk.get("error"):
                        self.error = str(chunk["error"])[:200]
                    if chunk.get("usage"):
                        self.tokens = max(self.tokens, chunk["usage"].get("completion_tokens") or 0)
                    for c in chunk.get("choices") or []:
                        said = (c["delta"].get("reasoning_content") or "") + (c["delta"].get("content") or "")
                        if said:
                            self.first = self.first or time.monotonic() - self.t0
                            self.said += said
        except httpx.HTTPError as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self.end = time.monotonic() - self.t0
            self.tokens = self.tokens or len(self.said) // 4

    @property
    def tps(self) -> float:
        return self.tokens / max(0.01, (self.end or 0) - (self.first or 0))


def fire(base: str, n: int, *, kind: str, tokens: int, out: int, head: Optional[dict[str, str]] = None, first: int = 0) -> list[Shot]:
    shots = [Shot(base, prompt(kind, tokens, out, first + i), out=out, head=head) for i in range(n)]
    for s in shots:
        s.start()
    return shots


def turn() -> dict[str, str]:
    return {"X-Hoard-App": "banco", "X-Hoard-For": "persona", "X-Hoard-Turn": f"page.banco{time.time_ns() % 10**6}.{int(time.time())}.{time.time_ns():x}"}


def background(cls: str = "back") -> dict[str, str]:
    return {"X-Hoard-App": "banco", "X-Hoard-For": "fondo", "X-Hoard-Class": cls}


def person(base: str, head: Optional[dict[str, str]], tries: int, tokens: int = 1500, out: int = 400) -> dict[str, float]:
    got = []
    for i in range(tries):
        s = fire(base, 1, kind="persona", tokens=tokens, out=out, head=head and turn(), first=900 + i)[0]
        s.join()
        if s.error:
            raise SystemExit(f"La petición de la persona falla: {s.error}")
        got.append(s)
        time.sleep(0.5)
    return {"first_s": round(statistics.median(s.first or 0 for s in got), 2), "tps": round(statistics.median(s.tps for s in got), 1), "end_s": round(statistics.median(s.end or 0 for s in got), 1)}


def main() -> int:
    global SIM, MODEL
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--url", default="")
    ap.add_argument("--direct", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--quick", action="store_true", help="only what a person notices")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    SIM = a.sim
    if a.sim:
        return simulated(a)
    if not a.url or not a.direct:
        ap.error("--url and --direct, or --sim")
    return measure(a.url.rstrip("/"), a.direct.rstrip("/"), a)


def simulated(a: argparse.Namespace) -> int:
    from prometheus_hoard.modelq import ModelQueue
    from sim_model import Served, SimModel, free

    with Served(SimModel()) as server, tempfile.TemporaryDirectory() as folder:
        conf = {"queue_enabled": True, "queue_port": free(), "queue_host": "127.0.0.1", "queue_public_url": "", "queue_limits": {}}
        q = ModelQueue(Path(folder) / "q.sqlite3", lambda: {"targets": [{"key": "sim", "base_url": server.url, "models": ["deepseek-v4.1-flash"], "engine": "sglang"}]}, conf)
        q.start()
        q.wait_up()
        try:
            return measure(q.address(), server.url, a)
        finally:
            q.stop()


def measure(url: str, direct: str, a: argparse.Namespace) -> int:
    global MODEL
    MODEL = httpx.get(direct + "/models", timeout=10, trust_env=False).json()["data"][0]["id"]
    state = httpx.get(url[:-3] + "/hoard/queue", timeout=10, trust_env=False).json()
    if (state["running"] or state["outside"]) and not a.force:
        print("Alguien está usando el modelo ahora mismo. Con --force se mide igual.")
        return 1
    out: dict[str, Any] = {"model": MODEL, "at": time.strftime("%Y-%m-%d %H:%M"), "sim": SIM}
    fire(direct, 1, kind="calienta", tokens=500, out=60)[0].join()

    print("\nCuántas a la vez (directo al servidor, respuestas de 400 tokens)")
    print(f"{'a la vez':>9} {'tok/s en total':>15} {'cada una':>9} {'primera palabra':>16}")
    out["levels"] = []
    for n in ((1, 4) if a.quick else (1, 2, 4, 6, 8, 12, 16)):
        t = time.monotonic()
        shots = fire(direct, n, kind=f"nivel{n}", tokens=800, out=400)
        for s in shots:
            s.join()
        bad = [s.error for s in shots if s.error]
        if bad:
            print("  falla:", bad[0])
            break
        took = time.monotonic() - t
        row = {"n": n, "total_tps": round(sum(s.tokens for s in shots) / took, 1), "each_tps": round(statistics.median(s.tps for s in shots), 1),
               "first_s": round(statistics.median(s.first or 0 for s in shots), 2)}
        out["levels"].append(row)
        print(f"{n:>9} {row['total_tps']:>15} {row['each_tps']:>9} {row['first_s']:>14} s")

    print("\nUna persona (pregunta de 1.500 tokens, respuesta de 400)")
    print(f"{'':34} {'empieza':>9} {'tok/s':>7} {'acaba':>8}")
    tries = 1 if a.quick else 3
    out["person"] = {}

    def show(name: str, key: str, row: dict[str, float]) -> None:
        out["person"][key] = row
        print(f"{name:34} {row['first_s']:>7} s {row['tps']:>7} {row['end_s']:>6} s")

    show("sola", "alone", person(url, turn(), tries))
    for label, key, base, head, headp in (("con 6 de fondo, sin cola", "six_direct", direct, None, None), ("con 6 de fondo, con cola", "six_queue", url, background(), turn())):
        shots = fire(base, 6, kind=key, tokens=1200, out=2500, head=head)
        end = time.monotonic() + 60
        # Somebody has just been there, so the queue lets in a handful and not the six.
        inside = 6 if key == "six_direct" else min(6, int(state["limits"].get("beside") or 6))
        while sum(1 for s in shots if s.first) < inside and time.monotonic() < end:
            time.sleep(0.1)
        show(label, key, person(base, headp, tries))
        if key == "six_queue":
            for s in shots:
                s.join(300)
            whole = [s for s in shots if not s.error and s.tokens >= 2000]
            paused = sum(1 for s in shots if any(n["state"] == "paused" for n in s.notes))
            out["resumed"] = {"paused": paused, "finished": len(whole), "errors": [s.error for s in shots if s.error][:3]}
            print(f"  las 6 de fondo: {paused} se pausaron y {len(whole)} acabaron enteras")
            sample = next((s for s in shots if any(n["state"] == "paused" for n in s.notes)), None)
            if sample and not SIM:
                out["resumed"]["sample"] = sample.said[:6000]
        for s in shots:
            s.halt.set()
        for s in shots:
            s.join(20)
        time.sleep(4)
    long = 20000 if a.quick else 60000
    for label, key, base, head, headp in (("mientras se lee uno largo, sin cola", "read_direct", direct, None, None), ("mientras se lee uno largo, con cola", "read_queue", url, background(), turn())):
        shots = fire(base, 1, kind=key, tokens=long, out=50, head=head)
        time.sleep(1.5)
        show(label, key, person(base, headp, 1))
        for s in shots:
            s.join(120)
        time.sleep(4)

    text = prompt("iguales", 1500, 300, 7)
    twins = [Shot(url, text, out=300, head={"X-Hoard-App": f"app-{i}", "X-Hoard-For": "igual", "X-Hoard-Class": "back"}) for i in range(2)]
    for s in twins:
        s.start()
    for s in twins:
        s.join()
    out["twins_same"] = twins[0].said == twins[1].said
    print(f"\nDos que piden lo mismo reciben la misma respuesta: {'sí' if out['twins_same'] else 'no'}")

    victim = Shot(url, prompt("cancela", 500, 3000, 3), out=3000, head={**background(), "X-Hoard-Ticket": "q_banco_cancela"})
    victim.start()
    while victim.first is None and not victim.error:
        time.sleep(0.05)
    t = time.monotonic()
    httpx.post(url[:-3] + "/hoard/cancel", json={"ticket": "q_banco_cancela"}, timeout=10, trust_env=False)
    freed = None
    while time.monotonic() - t < 15:
        try:
            loads = httpx.get(direct[:-3] + "/v1/loads", params={"include": "core"}, timeout=5, trust_env=False).json()["loads"]
        except (httpx.HTTPError, KeyError, ValueError):
            break
        if not sum(x.get("num_running_reqs") or 0 for x in loads):
            freed = round(time.monotonic() - t, 2)
            break
        time.sleep(0.1)
    out["cancel_s"] = freed
    print(f"Cancelar: el servidor queda libre en {freed} s" if freed is not None else "Cancelar: el servidor no dice cuántas tiene")

    if len(out["levels"]) > 3:
        out["limits"] = suggest(out["levels"])
        print(f"\nLímites que saldrían de esto: {json.dumps(out['limits'])}  (ajuste queue_limits)")
    if a.json:
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


def suggest(levels: list[dict[str, float]]) -> dict[str, int]:
    """With nobody there, as many as still add up; with somebody around, the ones that leave a person who comes in half of the machine."""
    best = max(r["total_tps"] for r in levels)
    alone = min(r["n"] for r in levels if r["total_tps"] >= 0.88 * best)
    single = levels[0]["each_tps"]
    around = max([r["n"] - 1 for r in levels if r["each_tps"] >= 0.45 * single] or [1])
    return {"alone": max(2, min(int(alone), 14)), "around": max(1, min(int(around), 6))}


if __name__ == "__main__":
    raise SystemExit(main())
