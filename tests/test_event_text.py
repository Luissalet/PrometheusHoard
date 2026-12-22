"""What the feed of the front page says: each type that the app tells has a phrase, in both languages, and nobody reads the name of a type."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"

SEEN = [
    {"type": "model.away", "why": "unloaded", "back_at": None}, {"type": "model.away", "why": "unloaded", "back_at": 1766380000.0}, {"type": "model.away", "why": "loading", "back_at": None},
    {"type": "model.away", "why": "down", "back_at": None}, {"type": "model.back", "waiting": 0}, {"type": "model.back", "waiting": 3},
    *({"type": "model.pace", "app": "mopple", "task": "", "pace": p} for p in ("normal", "slow", "night", "off")),
    {"type": "house.happened", "name": "Hub", "es": "Hub volvió solo", "en": "Hub came back by itself"}, {"type": "house.notice", "title": "Falta sitio en Spark1", "body": "Quedan 3 GB"},
    {"type": "workshop.changing", "operation": "open", "nodes": ["spark1"]}, {"type": "workshop.changing", "operation": "close", "nodes": ["spark1"]},
    *({"type": "workshop.changed", "operation": op, "state": st, "nodes": ["spark1"], "error": None} for op in ("open", "close") for st in ("done", "failed", "cancelled")),
    {"type": "workshop.changed", "returns": {"when": "manual"}}, {"type": "workshop.closing", "nodes": ["spark1"], "at": 1.0}, {"type": "workshop.opened", "nodes": ["spark1"], "names": ["Spark1"]},
    {"type": "workshop.model_ready", "recipe": "big", "nodes": ["spark1"]}, *({"type": f"job.{s}", "title": "Malla", "job_id": "x"} for s in ("queued", "started", "done", "failed", "cancelled")),
    {"type": "something.new", "title": "Algo"}, {"type": "something.new", "node": "spark1"},
]


def said(events: list[dict]) -> dict[str, list[str]]:
    script = f"""import {{ eventText }} from {json.dumps((SRC / 'event-text.js').as_uri())}; import {{ makeT }} from {json.dumps((SRC / 'i18n.js').as_uri())};
const ov = {{ nodes: [{{ id: "spark1", name: "Spark1" }}], deployments: [{{ recipe: "big", title: "Big model" }}] }};
const out = {{}}; for (const lang of ["es", "en"]) out[lang] = {json.dumps(events)}.map((e) => eventText(e, makeT(lang), ov, lang)); console.log(JSON.stringify(out));"""
    done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_no_event_is_told_by_the_name_of_its_type():
    out = said(SEEN)
    for lang, lines in out.items():
        for event, line in zip(SEEN, lines):
            assert line.strip() and event["type"] not in line and "ev_" not in line and "{" not in line and "undefined" not in line, (lang, event, line)
    assert out["es"][0] == "El modelo está descargado" and out["en"][0] == "The model is unloaded"
    told = dict(zip(((e["type"], e.get("operation"), e.get("state")) for e in SEEN), out["es"]))
    assert told["workshop.changed", "open", "done"] == "Spark1: en taller" and "no ha salido" in told["workshop.changed", "open", "failed"]
    assert out["en"][SEEN.index(next(e for e in SEEN if e["type"] == "house.happened"))] == "Hub came back by itself"


def test_every_type_written_in_the_code_has_a_phrase():
    words = (SRC / "i18n.js").read_text(encoding="utf-8")
    kinds: set[str] = set()
    for path in (ROOT / "prometheus_hoard").rglob("*.py"):
        if "hoard_link" in path.parts:
            continue
        code = path.read_text(encoding="utf-8")
        kinds |= set(re.findall(r"""(?:emit|_event|on_event)\(\s*"([a-z_]+\.[a-z_]+)\"""", code))
        for prefix, call in (("workshop", "_tell"), ("model", "_say")):
            if path.parent.name in ("workshop", "modelq"):
                if (prefix == "workshop") == (path.parent.name == "workshop") and path.name != "tasks.py":
                    kinds |= {f"{prefix}.{k}" for k in re.findall(rf"""{call}\("([a-z_]+)\"""", code)}
    assert {"model.away", "house.notice", "workshop.opened", "power.wake"} <= kinds
    silent = sorted(k for k in kinds if f"  ev_{k.replace('.', '_')}: [" not in words and k not in ("workshop.changed", "model.pace"))
    assert not silent, f"without a phrase: {silent}"
