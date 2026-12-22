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
from prometheus_hoard.hoard_link import fam_related

ROOT = Path(__file__).resolve().parent.parent
HUB = Path(os.environ.get("HOARD_HUB_DIR") or ROOT.parent / "Hoard Hub")
CLIENT = ROOT / "client" / "src"

# (uri, locator, path expected under the app's address)
CASES = [
    ("hoard://prometheus/procedure/i-27", None, "/#/?incident=i-27&from=family"),
    ("hoard://prometheus/incident/i-27", None, "/#/?incident=i-27&from=family"),
    ("hoard://prometheus/job/j-20260101-abc", None, "/#/modelos?s=jobs&job=j-20260101-abc"),
    ("hoard://prometheus/job/a%20b", None, "/#/modelos?s=jobs&job=a%20b"),
    ("hoard://prometheus/node/spark2", None, "/#/spark/spark2?from=family"),
    ("hoard://prometheus/history/spark2", None, "/#/historial/spark2?from=family"),
    ("hoard://prometheus/serving/demo", None, "/#/sirviendo?recipe=demo&from=family"),
    ("hoard://prometheus/recipe/demo-recipe", None, "/#/modelos?s=recipes&recipe=demo-recipe"),
    ("hoard://prometheus/desktop/spark2", None, "/#/escritorio/spark2?from=family"),
    ("hoard://prometheus/folder/spark2/home", None, "/#/archivos/spark2?folder=home"),
    ("hoard://prometheus/file/spark2/home/lab/notes%20%26%20tests.txt", None,
     "/#/archivos/spark2?file=home/lab/notes%20%26%20tests.txt"),
]
NOT_LINKED = ["hoard://prometheus/deployment/d1", "hoard://prometheus/job/a/b", "hoard://prometheus/file/spark2/home/%2E%2E/file"]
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
    assert answer["errors"] == [] and answer["patterns"] == len(declared) == 11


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
    page = client.get("/")
    assert page.status_code == 200 and '<div id="root">' in page.text.replace("'", '"')
    assert re.search(r'src="(/assets/index-[^"]+\.js)"', page.text)
    built = "".join(p.read_text(encoding="utf-8") for p in (CLIENT.parents[1] / "prometheus_hoard/static/assets").glob("*.js"))
    assert '.get("job")' in built                                  # the shipped build reads the address
    job = call("model_download", {"node": "spark2", "repo": "https://huggingface.co/demo/tiny-model"})
    assert call("job_get", {"job": job["id"]})["id"] == job["id"] and "/" not in job["id"]
    assert NODE_ID.match(job["node"])                                                # what #/spark/<id> receives
def test_family_related_uses_a_saved_title_and_shared_memory_cache(client, services, call, monkeypatch):
    recipe = services.recipes.list()[0]
    uri = "hoard://prometheus/recipe/" + recipe["name"]
    title = "Archive Diagnostics"
    monkeypatch.setattr(services.recipes, "load", lambda name: {**recipe, "title": title})
    wire = []

    def recall(query, **options):
        wire.append((query, options))
        return {"ok": True, "result": [{"uri": "hoard://notes/document/fixture", "title": "Diagnostic guide", "scope": {"sphere": "personal"}}]}

    fam_related.forget()
    monkeypatch.setattr(fam_related._know, "recall", recall)
    monkeypatch.setattr(fam_related, "_apps", lambda timeout: {"notes": {"url": "https://example.test", "name": "Notes"}})
    try:
        answer = client.get("/api/family/related", params={
            "uri": uri, "title": "forged title", "text": "private log", "scope": "unknown", "limit": 9999,
        })
        assert answer.status_code == 200 and answer.headers["Cache-Control"] == "no-store"
        assert answer.json()["items"][0]["uri"] == "hoard://notes/document/fixture"
        assert not any("url" in app for app in answer.json()["apps"])
        assert len(wire) == 1
        query, options = wire[0]
        assert query == fam_related.query_for(title)["query"]
        assert options["scope"] is None and options["limit"] == fam_related.ask_size(6)
        assert call("family_related", {"uri": uri})["cached"] is True
        assert len(wire) == 1
    finally:
        fam_related.forget()


@pytest.mark.parametrize("kind, expected", [("app_down", "memory_unavailable"), ("tool_error", "memory_error"), (None, None)])
def test_family_related_distinguishes_empty_from_failure(client, services, monkeypatch, kind, expected):
    node = next(iter(services.cluster.nodes.values()))
    monkeypatch.setitem(node.conf, "name", "Archive Diagnostics")
    monkeypatch.setattr(fam_related._know, "recall", lambda *a, **k: (
        {"ok": False, "kind": kind} if kind else {"ok": True, "result": []}
    ))
    fam_related.forget()
    try:
        answer = client.get("/api/family/related", params={"uri": f"hoard://prometheus/node/{node.id}"}).json()
        assert answer["ok"] is (kind is None)
        assert answer["reason"] == expected
        assert answer["items"] == []
    finally:
        fam_related.forget()


def test_non_related_details_do_not_query_memory(client, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("memory must not receive private or unrecognised details")

    monkeypatch.setattr(fam_related._know, "recall", unexpected)
    for uri in [
        "hoard://prometheus/job/fixture",
        "hoard://prometheus/file/demo/home/report",
        "hoard://prometheus/node/unknown",
        "hoard://notes/document/fixture",
    ]:
        answer = client.get("/api/family/related", params={"uri": uri, "title": "Archive Diagnostics"})
        assert answer.json()["reason"] == "declined"


def test_incident_related_reads_only_its_saved_title(services, call, monkeypatch):
    alerts = services.alerts
    alerts._open("spark:demo", "spark", "demo", "Archive Diagnostics", started=alerts.clock(),
                 error="Sample outage", expected=False, node="demo")
    item = call("alerts")["active"][0]
    wire = []

    def recall(query, **options):
        wire.append(query)
        return {"ok": True, "result": [{"uri": "hoard://notes/document/fixture",
                                        "title": "Diagnostic guide", "scope": {"sphere": "personal"}}]}

    monkeypatch.setattr(fam_related._know, "recall", recall)
    monkeypatch.setattr(fam_related, "_apps", lambda timeout: {})
    fam_related.forget()
    try:
        answer = call("family_related", {"uri": "hoard://prometheus/incident/" + item["id"]})
        assert [hit["title"] for hit in answer["items"]] == ["Diagnostic guide"]
        assert wire == [fam_related.query_for(item["name"])["query"]]
    finally:
        fam_related.forget()


def test_family_browser_modules_are_served(client):
    for path, marker in [
        ("/api/family/related.js", "class HoardRelated"),
        ("/api/family/uri-links.js", "class HoardLinks"),
    ]:
        response = client.get(path)
        assert response.status_code == 200
        assert "javascript" in response.headers["Content-Type"]
        assert marker in response.text
    assert response.text.count("isLocalUrl(res.url)") >= 1
    assert _manifest()["x-knowledge"]["writes"] == ["procedure"]
