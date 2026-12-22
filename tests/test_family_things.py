"""What the family sees of Prometheus, what it can hand over, and changes that wait for the person."""
import json
from pathlib import Path

import pytest

from prometheus_hoard.agent_tools import tool_catalog
from prometheus_hoard.hoard_link import fam_materials as fm


@pytest.fixture
def agent(client, services):
    def _call(name, args=None, status=200, **headers):
        r = client.post("/api/agent/call", json={"name": name, "arguments": args or {}}, headers={"Authorization": f"Bearer {services.token}", **headers})
        assert r.status_code == status, r.text
        body = r.json()
        return body.get("result", body) if isinstance(body, dict) else body
    return _call


def test_the_manifest_matches_the_tools():
    manifest = json.loads(Path("faustus-plugin.json").read_text(encoding="utf-8"))
    said = fm.read_declaration(manifest["x-family"], app="prometheus")
    assert not said["errors"] and len(said["things"]) == 5 and not fm.check_tools(said, tool_catalog())


def test_things_previews_and_materials(client, call, services):
    services.recipes.start("glm53-tp3", wait=True)
    call("deploy_at", {"recipe": "qwen38-27b-1m", "at": "+2h", "reason": "de noche"})
    things = client.get("/api/family/things").json()["things"]
    assert {"node", "recipe", "plan"} <= {t["kind"] for t in things}
    for t in things:
        seen = client.get("/api/family/things/preview", params={"uri": t["uri"]}).json()
        assert seen["ok"] and seen["blocks"], t
        for type_ in t["formats"]:
            r = client.get("/api/family/material", params={"uri": t["uri"], "type": type_, "raw": 1})
            assert r.status_code == 200 and r.content, (t, type_)
    plan = next(t for t in things if t["kind"] == "plan")
    assert "BEGIN:VEVENT" in client.get("/api/family/material", params={"uri": plan["uri"], "type": "deadline/ics", "raw": 1}).text
    assert client.get("/api/family/things/preview", params={"uri": "hoard://prometheus/node/nope"}).status_code == 404


def test_a_file_arrives_at_a_spark(call, tmp_path):
    source = tmp_path / "informe.pdf"
    source.write_bytes(b"%PDF-1.4 demo")
    out = call("file_receive", {"node": "spark2", "path": str(source), "name": "Informe de enero"})
    assert out["path"].endswith("/Recibidos/Informe de enero.pdf")
    assert [e["name"] for e in call("files_list", {"node": "spark2", "path": "~/Recibidos"})["entries"]] == ["Informe de enero.pdf"]
    call("file_receive", {"node": "spark2", "path": str(tmp_path / "nada")}, 404)


def test_a_recipe_change_waits_and_is_kept_in_part(client, agent, services):
    folder = services.recipes.folder / "qwen38-27b-1m"
    raw = json.loads((folder / "recipe.json").read_text(encoding="utf-8"))
    agent("recipe_write", {"recipe": "qwen38-27b-1m", "overwrite": True, "definition": {**raw, "memory_gb": 48, "description": "Para el día a día"},
                           "scripts": {"start.sh": "#!/bin/bash\necho start $PROM_NODE --fast\n", "stop.sh": (folder / "stop.sh").read_text(encoding="utf-8")}}, **{"X-Hoard-Mode": "propose", "X-Agent-Id": "prueba"})
    assert json.loads((folder / "recipe.json").read_text(encoding="utf-8")) == raw and "--fast" not in (folder / "start.sh").read_text(encoding="utf-8")
    p = client.get("/api/family/proposals", params={"uri": "hoard://prometheus/recipe/qwen38-27b-1m"}).json()["proposals"][0]
    p = client.get("/api/family/proposals/" + p["id"]).json()
    changes = {c["path"]: c["id"] for c in p.get("changes") or p["proposal"]["changes"]}
    assert "memory_gb" in changes and "description" in changes and any(k.startswith("scripts/start.sh") for k in changes)
    keep = [v for k, v in changes.items() if k != "description"]
    assert client.post(f"/api/family/proposals/{p.get('id') or p['proposal']['id']}/decide", json={"keep": keep, "discard": [changes["description"]]}).status_code == 200
    after = json.loads((folder / "recipe.json").read_text(encoding="utf-8"))
    assert after["memory_gb"] == 48 and "description" not in after and "--fast" in (folder / "start.sh").read_text(encoding="utf-8")
    assert client.post(f"/api/family/proposals/{p.get('id') or p['proposal']['id']}/undo", json={}).status_code == 200
    assert json.loads((folder / "recipe.json").read_text(encoding="utf-8")) == raw and "--fast" not in (folder / "start.sh").read_text(encoding="utf-8")


def test_loading_as_a_proposal_loads_nothing(agent, services):
    agent("deploy_start", {"recipe": "qwen38-27b-1m"}, **{"X-Hoard-Mode": "propose", "X-Agent-Id": "prueba"})
    assert (services.recipes.state.get("qwen38-27b-1m") or {}).get("state", "stopped") == "stopped"
