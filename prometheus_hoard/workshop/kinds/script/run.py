"""A bash script somebody wrote, with its time limit. ``@@{...}`` lines it prints are its progress."""
import os
import subprocess

from taller import order

o = order()
path = o.folder / "guion.sh"
path.write_text(o.params["script"].replace("\r\n", "\n") + "\n", encoding="utf-8")
env = {**os.environ, "IN": str(o.folder / "in"), "OUT": str(o.out)}
try:
    rc = subprocess.run(["bash", str(path)], cwd=o.folder, env=env, stdin=subprocess.DEVNULL, timeout=o.params["hours"] * 3600).returncode
except subprocess.TimeoutExpired:
    raise SystemExit(f"ERROR: it ran for {o.params['hours']} h, its limit") from None
if rc:
    raise SystemExit(f"ERROR: the script ended with {rc}")
files = [p for p in o.out.rglob("*") if p.is_file() and p.name != ".keep"]
if not files:
    (o.out / "hecho.txt").write_text("ok\n", encoding="utf-8")
o.done(f"{len(files)} {'fichero' if len(files) == 1 else 'ficheros'}", f"{len(files)} {'file' if len(files) == 1 else 'files'}", main=str(files[0].relative_to(o.out)) if files else "hecho.txt")
