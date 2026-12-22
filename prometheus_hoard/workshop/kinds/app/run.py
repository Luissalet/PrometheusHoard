"""The worker an app runs on its own GPU, run here: its code comes in a package, its files beside it, and what it prints goes back as it is.

``command`` is the list the app would run, with ``{python}``, ``{code}``, ``{in}``, ``{out}`` and ``{models}`` where paths go. ``models`` brings weights
once: ``[{"repo", "revision"?, "to", "files"?}]``, kept in ``tools/models/<to>``. What the worker prints reaches the app through the log."""
import json
import os
import re
import subprocess
import sys
import tarfile

from taller import order

o = order()
code = o.folder / "code"
if o.params["code"]:
    package = o.folder / "in" / o.params["code"]
    code.mkdir(exist_ok=True)
    with tarfile.open(package) as tar:
        tar.extractall(code, filter="data")
for m in o.params["models"] or []:
    target = o.models / m["to"]
    mark = target / f".ready-{m['repo'].replace('/', '-')}-{(m.get('revision') or 'main')[:12]}"
    if not mark.exists():
        o.say(0.03, "Bajando los pesos (solo la primera vez)", "Downloading the weights (only the first time)")
        from huggingface_hub import snapshot_download

        snapshot_download(m["repo"], revision=m.get("revision"), local_dir=target, allow_patterns=m.get("files"))
        mark.write_text("ok", encoding="utf-8")
python = sys.executable
if o.params["packages"]:
    import hashlib

    tag = hashlib.sha256("\n".join(sorted(o.params["packages"])).encode()).hexdigest()[:10]
    extra = o.root / "tools" / "envs" / f"app-{tag}"
    if not (extra / ".ready").exists():
        o.say(0.03, "Instalando sus paquetes (solo la primera vez)", "Installing its packages (only the first time)")
        subprocess.run(["uv", "pip", "install", "-q", "--target", str(extra), "--python", python, "--no-deps", *o.params["packages"]], check=True)
        (extra / ".ready").touch()
    os.environ["PYTHONPATH"] = str(extra)
places = {"python": python, "code": str(code), "in": str(o.folder / "in"), "out": str(o.out), "models": str(o.models)}


def fill(value):
    for key, path in places.items():
        value = value.replace("{" + key + "}", path)
    return value


for path in (o.folder / "in").glob("*.json"):            # the app's own order: the same places inside it
    text = path.read_text(encoding="utf-8")
    if any("{" + k + "}" in text for k in places):
        path.write_text(fill(text), encoding="utf-8")
env = {**os.environ, **{k: fill(str(v)) for k, v in (o.params["env"] or {}).items()}}
worker = subprocess.Popen([fill(str(a)) for a in o.params["command"]], cwd=code if code.exists() else o.folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
last, reason = "", ""
for line in worker.stdout:                               # it goes on as it came; its last complaint is what the person reads if it fails
    print(line, end="", flush=True)
    if line.strip() and not line.startswith("@@"):
        last = line.strip()
        if re.match(r"\s*(ERROR|[A-Za-z_.]*(Error|Exception))\b", line):
            reason = last
rc = worker.wait()
if rc:
    raise SystemExit("ERROR: " + (reason or last or f"the worker ended with {rc}").removeprefix("ERROR: ")[:380])
files = [p for p in o.out.rglob("*") if p.is_file() and p.name != ".keep"]
o.done(f"{len(files)} ficheros", f"{len(files)} files", main=str(files[0].relative_to(o.out)) if files else "")
