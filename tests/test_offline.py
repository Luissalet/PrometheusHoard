"""The page comes compressed and its worker keeps readings only, never an action."""
import json
import re


def test_worker_and_compression(client):
    r = client.get("/sw.js")
    assert r.status_code == 200 and "no-cache" in r.headers["cache-control"] and "__" not in re.sub(r"[A-Za-z]__", "", r.text.split("self.addEventListener")[0])
    reads = json.loads(re.search(r"const READS = new Set\((\[.*?\])\)", r.text)[1])
    assert "sparks_overview" in reads and "deployments" in reads and "plans_list" in reads and "workshop_status" in reads
    assert not {"deploy_start", "power", "workshop_open", "settings_set", "file_write", "spark_exec"} & set(reads)
    r = client.get("/api/overview", headers={"accept-encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.json()["nodes"]


def test_files_keep_their_bytes(client, call):
    call("file_write", {"node": "spark1", "path": "~/largo.txt", "content": "x" * 5000})
    r = client.get("/api/files/download", params={"node": "spark1", "path": "~/largo.txt"}, headers={"accept-encoding": "gzip"})
    assert "content-encoding" not in r.headers and r.headers["content-length"] == "5000" and r.text == "x" * 5000
