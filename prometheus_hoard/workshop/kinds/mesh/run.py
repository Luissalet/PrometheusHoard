"""A picture becomes a mesh with Vulcan's engine (TRELLIS.2), whole on the one GPU of the Spark."""
import json
import re
import shutil
import subprocess
import sys

import numpy as np
from PIL import Image

from taller import order

STAGES = {"preparing_image": ("Preparando la imagen", "Preparing the picture"), "loading_models": ("Cargando el modelo", "Loading the model"),
          "preparing_geometry": ("Mirando la imagen", "Looking at the picture"), "building_structure": ("Dando forma", "Finding the shape"),
          "generating_shape": ("Modelando", "Modelling"), "adding_detail": ("Añadiendo detalle", "Adding detail"), "generating_materials": ("Pintando", "Painting"),
          "decoding_materials": ("Creando la malla", "Building the mesh"), "preparing_export": ("Preparando los ficheros", "Preparing the files"),
          "smoothing_preview": ("Suavizando", "Smoothing"), "complete": ("Hecho", "Done")}


def picture(ply, path, size=900):
    """A look at the mesh from three quarters: its vertices are dense enough to paint them one by one, the nearest last."""
    import trimesh

    mesh = trimesh.load(ply, process=False)
    points, colours = np.asarray(mesh.vertices, np.float32), np.asarray(mesh.visual.vertex_colors)[:, :3].astype(np.float32) / 255
    a, b = np.asarray(mesh.faces[:, 1]), np.asarray(mesh.faces[:, 2])
    first = np.asarray(mesh.faces[:, 0])
    normals = np.zeros_like(points)
    face = np.cross(points[a] - points[first], points[b] - points[first])
    for corner in (first, a, b):
        for axis in range(3):
            normals[:, axis] += np.bincount(corner, face[:, axis], len(points))
    normals /= np.linalg.norm(normals, axis=1, keepdims=True) + 1e-9
    turn, tilt = np.radians(32), np.radians(14)
    spin = np.array([[np.cos(turn), 0, -np.sin(turn)], [0, 1, 0], [np.sin(turn), 0, np.cos(turn)]])
    nod = np.array([[1, 0, 0], [0, np.cos(tilt), -np.sin(tilt)], [0, np.sin(tilt), np.cos(tilt)]])
    view = (nod @ spin).astype(np.float32)
    p, n = (points - (points.max(0) + points.min(0)) / 2) @ view.T, normals @ view.T
    scale = size * 0.86 / max(np.ptp(p[:, 0]), np.ptp(p[:, 1]))
    n[n[:, 2] < 0] *= -1
    light = np.clip(n @ np.array([-0.45, 0.62, 0.64], np.float32), 0, 1)
    shade = np.clip(colours ** 0.95 * (0.42 + 0.72 * light[:, None]) + 0.10 * light[:, None] ** 24, 0, 1)
    x, y = (p[:, 0] * scale + size / 2).astype(int), (size / 2 - p[:, 1] * scale).astype(int)
    near = np.argsort(p[:, 2], kind="stable")
    out = np.full((size, size, 3), (38, 39, 41), np.uint8)
    dots = (shade * 255).astype(np.uint8)
    reach = 2 if len(points) < 9e5 else 1
    for dx in range(reach + 1):
        for dy in range(reach + 1):
            px, py = x[near] + dx, y[near] + dy
            ok = (px >= 0) & (px < size) & (py >= 0) & (py < size)
            if dx == dy == 0:
                depth = np.full((size, size), -1e9, np.float32)
            order_z = p[near, 2][ok]
            np.maximum.at(depth, (py[ok], px[ok]), order_z)
    for dx in range(reach + 1):
        for dy in range(reach + 1):
            px, py = x + dx, y + dy
            ok = (px >= 0) & (px < size) & (py >= 0) & (py < size)
            top = np.zeros(len(p), bool)
            top[ok] = p[ok, 2] >= depth[py[ok], px[ok]] - 1e-6
            out[py[top], px[top]] = dots[top]
    Image.fromarray(out).resize((size * 2 // 3, size * 2 // 3), Image.LANCZOS).save(path, quality=88)


o = order()
work = o.folder / "work"
work.mkdir(exist_ok=True)
spec = {"kind": "generate", "generator": "trellis", "image": str(o.inputs[0]), "output_dir": str(work), "model_root": str(o.models / "mesh"), "physical_gpus": [0],
        "resolution": int(o.params["resolution"]), "seed": o.params["seed"], "remove_background": o.params["remove_background"], "job_id": o.id}
(work / "request.json").write_text(json.dumps(spec), encoding="utf-8")
engine = o.root / "tools/kinds/mesh/engine/vulcan/studio_native/daedalus/daedalus/worker.py"
proc = subprocess.Popen([sys.executable, "-I", "-u", str(engine), str(work / "request.json")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
last = ""
for line in proc.stdout:
    try:
        event = json.loads(line)
    except ValueError:
        last = line.strip() or last
        continue
    if event.get("event") == "progress":
        es, en = STAGES.get(event["stage"], (event["stage"], event["stage"]))
        o.say(0.04 + 0.92 * event["progress"], es, en)
if proc.wait():
    failure = work / "failure.json"
    raise SystemExit("ERROR: " + (json.loads(failure.read_text(encoding="utf-8"))["message"] if failure.exists() else last))
result = json.loads((work / "artifacts.json").read_text(encoding="utf-8"))
name = re.sub(r"[^\w-]+", "-", o.title or "malla").strip("-") or "malla"
shutil.copy2(work / result["files"]["glb"], o.out / f"{name}.glb")
shutil.copy2(work / result["files"]["stl"], o.out / f"{name}.stl")
if o.params.get("everything"):                      # for the app that owns the engine: its folder as if it had worked there, to refine it later
    (o.out / "engine").mkdir(exist_ok=True)
    for item in work.iterdir():
        if item.is_file() and item.name != "request.json":
            shutil.copy2(item, o.out / "engine" / item.name)
o.say(0.98, "Sacando una foto", "Taking a picture")
picture(work / "model.ply", o.out / f"{name}.jpg")
m = result["metrics"]
faces = f"{m['faces']:,}".replace(",", ".")
o.done(f"{faces} caras" + ("" if m["watertight"] else ", con huecos por cerrar"), f"{m['faces']:,} faces" + ("" if m["watertight"] else ", with gaps to close"),
       main=f"{name}.glb", preview=f"{name}.jpg", faces=m["faces"], vertices=m["vertices"], watertight=m["watertight"], engine_s=round(result["engine_seconds"], 1))
