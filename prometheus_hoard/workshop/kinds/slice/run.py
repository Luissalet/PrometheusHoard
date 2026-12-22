"""A part to G-code with OrcaSlicer, without a window: with the profiles sent, or with its own by name."""
import json
import re
import subprocess
import time

from taller import order

o = order()
home = o.root / "tools/kinds/slice"
KINDS = ("machine", "process", "filament")


def catalogue():
    """kind -> name -> its profiles, of every maker."""
    out = {k: {} for k in KINDS}
    for path in (home / "profiles").resolve().rglob("*.json"):
        if not set(KINDS) & set(path.parts):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if data.get("type") in KINDS and data.get("name"):
            out[data["type"]].setdefault(data["name"], []).append((path, data))
    return out


def maker_of(path):
    parts = path.parts
    return parts[next(i for i, p in enumerate(parts) if p.startswith("profiles-")) + 1]


def resolve(kind, name, near=""):
    """A profile with everything it inherits already inside, as the slicer wants it."""
    found = profiles[kind].get(name)
    if not found:
        words = re.findall(r"\w+", name.lower())
        close = [n for n in profiles[kind] if all(w in n.lower() for w in words[:3])][:6]
        raise SystemExit(f"ERROR: there is no {kind} profile called {name!r}" + (". Close: " + "; ".join(close) if close else ""))
    path, data = next((f for f in found if near and maker_of(f[0]) == near), found[0])
    base = resolve(kind, data["inherits"], near or maker_of(path)) if data.get("inherits") else {}
    return {**base, **data}


def whole(kind, data, proof):
    """An exported profile that only says what it changes, completed with the one it comes from."""
    return {**resolve(kind, data["inherits"]), **data} if data.get("inherits") and proof not in data else data


own = {}
parts = [p for p in o.inputs if p.suffix.lower() != ".json"]
for p in o.inputs:
    if p.suffix.lower() == ".json":
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if data.get("type") not in KINDS:
            raise SystemExit(f"ERROR: {p.name} is not a printer, process or filament profile")
        own.setdefault(data["type"], []).append(data)
if not parts:
    raise SystemExit("ERROR: the part is missing")
o.say(0.05, "Preparando los perfiles", "Getting the profiles ready")
profiles = catalogue()
machine = whole("machine", own["machine"][0], "printable_area") if own.get("machine") else resolve("machine", o.params["machine"])
process = whole("process", own["process"][0], "layer_height") if own.get("process") else resolve("process", o.params["process"])
filaments = [whole("filament", f, "nozzle_temperature") for f in own.get("filament") or []]
if not filaments:
    name = o.params["filament"]
    if not name:
        fits = sorted({n for n, rows in profiles["filament"].items() for _, d in rows if machine["name"] in (d.get("compatible_printers") or [])}, key=len)
        plain = [n for n in fits if "pla" in n.lower() and not re.search(r"silk|cf|matte|support|hyper|high|wood", n, re.I)]
        name = next((n for n in plain if "generic" in n.lower()), plain[0] if plain else "")
        if not name:
            raise SystemExit("ERROR: that printer has no PLA profile of its own: choose a filament")
    filaments = [resolve("filament", name)]
if o.params["supports"] != "profile":
    process["enable_support"] = "1" if o.params["supports"] == "yes" else "0"
if o.params["infill"] is not None:
    process["sparse_infill_density"] = f"{o.params['infill']}%"
work = o.folder / "work"
work.mkdir(exist_ok=True)
paths = {}
for kind, rows in (("machine", [machine]), ("process", [process]), ("filament", filaments)):
    paths[kind] = []
    for i, d in enumerate(rows):
        d = {k: v for k, v in d.items() if k not in ("inherits", "compatible_printers_condition")} | {"from": "User", "instantiation": "true"}
        if kind != "machine":
            d["compatible_printers"] = [machine["name"]]                 # chosen on purpose for this printer
        path = work / f"{kind}-{i}.json"
        path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        paths[kind].append(str(path))
o.say(0.15, "Laminando", "Slicing")
command = [str(home / "orca/AppRun"), "--debug", "2", "--datadir", str(work / "profile"), "--load-settings", ";".join(paths["machine"] + paths["process"]),
           "--load-filaments", ";".join(paths["filament"]), "--orient", "1" if o.params["orient"] else "0", "--arrange", "1",
           "--outputdir", str(o.out), "--slice", "0", *(["--scale", str(o.params["scale"])] if o.params["scale"] != 1 else []), *map(str, parts)]
begun = time.time()
res = subprocess.run(command, capture_output=True, text=True, errors="replace", cwd=work)
log = (res.stdout + res.stderr).splitlines()
(work / "slicer.log").write_text("\n".join(log), encoding="utf-8")
verdict = {}
if (o.out / "result.json").exists():                 # the slicer's own account of how it went: not one of the results
    verdict = json.loads((o.out / "result.json").read_text(encoding="utf-8"))
    (o.out / "result.json").unlink()
codes = sorted(o.out.glob("*.gcode"))
if not codes:
    reason = verdict.get("error_string")
    errors = [ln for ln in log if re.search(r"\b(error|fatal)\b", ln, re.I)]
    raise SystemExit("ERROR: " + (reason or (errors[-1] if errors else (log[-1] if log else f"exit {res.returncode}")))[:400])
seconds, grams, layers = 0, 0.0, 0
for path in codes:
    text = path.read_text(encoding="utf-8", errors="replace")
    head = text[:60000] + text[-60000:]
    m = re.search(r"(?:total estimated time|estimated printing time[^=:\n]*)\s*[:=]\s*((?:\d+d )?(?:\d+h )?(?:\d+m )?(?:\d+s)?)", head)
    if m:
        seconds += sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+)([dhms])", m[1]))
    m = re.search(r"filament used \[g\]\s*=\s*([\d., ]+)", head)
    grams += sum(float(g) for g in re.findall(r"\d+(?:\.\d+)?", m[1])) if m else 0
    m = re.search(r"total layers? (?:number|count)[^\d\n]*(\d+)", head)
    layers += int(m[1]) if m else 0
if len(codes) == 1:
    codes = [codes[0].rename(o.out / f"{parts[0].stem}.gcode")]
span = f"{seconds // 3600} h {seconds % 3600 // 60} min" if seconds >= 3600 else f"{max(1, round(seconds / 60))} min"
o.done(f"{span}, {grams:.0f} g" + (f", {layers} capas" if layers else ""), f"{span}, {grams:.0f} g" + (f", {layers} layers" if layers else ""), main=codes[0].name,
       print_s=seconds, grams=round(grams, 1), layers=layers, plates=len(codes), machine=machine["name"], process=process["name"], filament=filaments[0]["name"], spent_s=round(time.time() - begun, 1))
