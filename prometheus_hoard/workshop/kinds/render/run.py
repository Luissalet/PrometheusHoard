"""A model or a scene to a picture or a video, with Blender's Cycles on every core."""
import json
import re
import subprocess
import time

from taller import ffmpeg, order

MODELS = (".blend", ".glb", ".gltf", ".obj", ".fbx", ".stl", ".ply")
o = order()
model = next((p for p in o.inputs if p.suffix.lower() in MODELS), None)
if model is None:
    raise SystemExit("ERROR: among the files there is no scene nor model")
width, height = (int(v) for v in o.params["size"].split("x"))
what, frames_dir = o.params["what"], o.folder / "frames"
frames_dir.mkdir(exist_ok=True)
still = o.out / f"{model.stem}.png"
spec = {"model": str(model), "what": what, "width": width, "height": height, "samples": o.params["samples"], "seconds": o.params["seconds"], "clay": o.params["clay"],
        "transparent": o.params["transparent"], "out": str(still) if what == "still" else str(frames_dir / "f-")}
(o.folder / "scene.json").write_text(json.dumps(spec), encoding="utf-8")
o.say(0.05, "Abriendo la escena", "Opening the scene")
proc = subprocess.Popen([str(o.root / "tools/kinds/render/blender"), "-b", "--factory-startup", "--python-exit-code", "3", "--python", str(o.kind / "scene.py"), "--", str(o.folder / "scene.json")],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
total, fps, begun, last, done, tail = 1, 24.0, time.time(), 0.0, 0, []
for line in proc.stdout:
    line = line.rstrip()
    if m := re.match(r"FRAMES (\d+) ([\d.]+)", line):
        total, fps = int(m[1]), float(m[2])
    elif line.startswith("Saved:"):
        done += 1
    m = re.search(r"Sample (\d+)/(\d+)", line)
    if (m or line.startswith("Saved:")) and time.time() - last > 1:
        last = time.time()
        share = min(0.999, (done + (int(m[1]) / int(m[2]) if m else 0)) / total)
        if share > 0.003:
            es, en = (f"Fotograma {min(done + 1, total)} de {total}", f"Frame {min(done + 1, total)} of {total}") if total > 1 else ("Calculando la luz", "Working out the light")
            o.say(0.06 + 0.9 * share, es, en, eta_s=(last - begun) * (1 - share) / share)
    if line and not line.startswith("Fra:"):
        tail = (tail + [line])[-40:]
if proc.wait() or not any(t.startswith("RENDERED") for t in tail):
    reason = next((t for t in tail if re.match(r"(ERROR|\w+(Error|Exception)): ", t.strip())), None) or next((t for t in reversed(tail) if "rror" in t), tail[-1] if tail else "")
    raise SystemExit("ERROR: " + reason.strip().replace("ERROR: ", ""))
spent = time.time() - begun
if what == "still":
    o.done(f"Imagen de {width}×{height} en {spent:.0f} s", f"{width}×{height} picture in {spent:.0f} s", main=still.name, preview=still.name, spent_s=round(spent, 1))
else:
    video = o.out / f"{model.stem}.mp4"
    o.say(0.97, "Montando el vídeo", "Putting the video together")
    ffmpeg(["-framerate", fps, "-pattern_type", "glob", "-i", frames_dir / "f-*.png", "-c:v", "libx264", "-crf", 17, "-pix_fmt", "yuv420p", "-movflags", "+faststart", video])
    first = sorted(frames_dir.glob("f-*.png"))[0]
    poster = o.out / f"{model.stem}.png"
    poster.write_bytes(first.read_bytes())
    o.done(f"{total} fotogramas de {width}×{height}", f"{total} frames of {width}×{height}", main=video.name, preview=poster.name, frames=total, each_s=round(spent / total, 1), spent_s=round(spent, 1))
