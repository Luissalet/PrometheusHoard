"""Family addresses of the cluster's work: the manifest patterns checked by the Hub's own resolver and the page routes
that open a job, a Spark and its history by id."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from prometheus_hoard.config import NODE_ID

ROOT = Path(__file__).resolve().parent.parent
HUB = Path(os.environ.get("HOARD_HUB_DIR") or ROOT.parent / "Hoard Hub")
CLIENT = ROOT / "client" / "src"

# (uri, locator, path expected under the app's address)
CASES = [
    ("hoard://prometheus/job/j-20260101-abc", None, "/#/modelos?s=jobs&job=j-20260101-abc"),
    ("hoard://prometheus/job/a%20b", None, "/#/modelos?s=jobs&job=a%20b"),
    ("hoard://prometheus/node/spark2", None, "/#/spark/spark2"),
    ("hoard://prometheus/history/spark2", None, "/#/historial/spark2"),
]
NOT_LINKED = ["hoard://prometheus/deployment/d1", "hoard://prometheus/job/a/b"]
RESOLVER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from hoard_link.hub.open_uri import declared_patterns, resolve
data = json.loads(sys.stdin.read())
family = data["manifest"].get("x-family") or {}
patterns, errors = declared_patterns(family)
apps = [{"id": data["manifest"]["id"], "name": data["manifest"]["name"], "url": "http://app.test", "state": "running",
         "launchable": True, "family": family}]
print(json.dumps({"patterns": len(patterns), "errors": errors,
                  "results": [resolve(c[0], c[1], apps) for c in data["cases"]]}))
"""


def _manifest() -> dict:
    return json.loads((ROOT / "faustus-plugin.json").read_text(encoding="utf-8"))


def _hub_resolve(tmp_path: Path, cases: list) -> dict:
    python = next((HUB / rel for rel in (".venv/Scripts/python.exe", ".venv/bin/python", "venv/Scripts/python.exe",
                                         "venv/bin/python") if (HUB / rel).is_file()), None)
    if python is None or not (HUB / "hoard_link" / "hub" / "open_uri.py").is_file():
        pytest.skip("the Hub repository (with its venv) is not next to this one; set HOARD_HUB_DIR")
    script = tmp_path / "resolve_with_hub.py"
    script.write_text(RESOLVER, encoding="utf-8")
    out = subprocess.run([str(python), str(script), str(HUB)], input=json.dumps({"manifest": _manifest(), "cases": cases}),
                         capture_output=True, text=True, timeout=120, cwd=str(tmp_path))
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_open_patterns_are_valid_for_the_hub(tmp_path):
    declared = _manifest()["x-family"]["open"]
    answer = _hub_resolve(tmp_path, [])
    assert answer["errors"] == [] and answer["patterns"] == len(declared) == 3


def test_each_uri_opens_the_exact_page(tmp_path):
    answer = _hub_resolve(tmp_path, [[u, loc] for u, loc, _ in CASES] + [[u, None] for u in NOT_LINKED])
    results = answer["results"]
    for (uri, locator, path), res in zip(CASES, results):
        assert res["ok"] and res["exact"], (uri, res)
        assert res["url"] == "http://app.test" + path, (uri, locator, res["url"])
    for uri, res in zip(NOT_LINKED, results[len(CASES):]):
        assert res["exact"] is False and res["url"] == "http://app.test/", uri


def test_the_routes_exist_in_the_interface(client, call):
    app = (CLIENT / "App.jsx").read_text(encoding="utf-8")
    for page in ("spark", "historial", "modelos"):
        assert re.search(rf'path: "{page}"', app)
    assert "param={route.param} query={route.query}" in app
    models = (CLIENT / "pages" / "Modelos.jsx").read_text(encoding="utf-8")
    assert 'openJob={query.get("job")}' in models and "useState(openJob || null)" in models
    assert "if (openJob) setSelected(openJob);" in models
    page = client.get("/")
    assert page.status_code == 200 and '<div id="root">' in page.text.replace("'", '"')
    bundle = re.search(r'src="(/assets/index-[^"]+\.js)"', page.text).group(1)
    assert '.get("job")' in client.get(bundle).text                                  # the shipped build reads the address
    job = call("model_download", {"node": "spark2", "repo": "https://huggingface.co/demo/tiny-model"})
    assert call("job_get", {"job": job["id"]})["id"] == job["id"] and "/" not in job["id"]
    assert NODE_ID.match(job["node"])                                                # what #/spark/<id> receives