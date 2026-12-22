"""What every kind of heavy work uses: its order, how it says it goes, its result, and the usual steps with ffmpeg."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


class Order:
    def __init__(self, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.id, self.params, self.title = data["id"], data["params"], data.get("title") or ""
        self.inputs = [Path(p) for p in data["inputs"]]
        self.out, self.root, self.models, self.kind = Path(data["out"]), Path(data["root"]), Path(data["models"]), Path(data["kind_dir"])
        self.folder = Path(path).resolve().parent
        self.started = time.time()
        self.out.mkdir(parents=True, exist_ok=True)

    def say(self, progress, es, en="", eta_s=None):
        line = {"progress": round(float(progress), 4), "es": es, "en": en or es}
        if eta_s is not None:
            line["eta_s"] = round(eta_s)
        print("@@" + json.dumps(line, ensure_ascii=False), flush=True)

    def done(self, es, en="", main="", preview="", **numbers):
        """``main``: the file to open; ``preview``: a picture of it; ``numbers``: what was measured."""
        (self.folder / "result.json").write_text(json.dumps({"summary": {"es": es, "en": en or es}, "main": main, "preview": preview, "numbers": numbers,
                                                             "seconds": round(time.time() - self.started, 1)}, ensure_ascii=False, indent=1), encoding="utf-8")
        self.say(1, "Hecho", "Done")


def order():
    return Order(sys.argv[1])


def seconds(text):
    h, m, s = text.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def probe(path):
    """``{duration, width, height, fps, audio, codec}`` of a video, a sound or a picture."""
    raw = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], capture_output=True, text=True).stdout
    data = json.loads(raw or "{}")
    video = next((s for s in data.get("streams") or [] if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in data.get("streams") or [] if s.get("codec_type") == "audio"), None)
    fps = 0.0
    if video and "/" in (video.get("avg_frame_rate") or ""):
        a, b = video["avg_frame_rate"].split("/")
        fps = float(a) / float(b) if float(b) else 0.0
    return {"duration": float((data.get("format") or {}).get("duration") or 0), "width": (video or {}).get("width"), "height": (video or {}).get("height"),
            "fps": round(fps, 3), "audio": bool(audio), "codec": (video or audio or {}).get("codec_name"), "size": int((data.get("format") or {}).get("size") or 0)}


def ffmpeg(args, total=0.0, tell=None, exe="ffmpeg"):
    """Run ffmpeg telling how far it is; raises with its last words when it fails."""
    proc = subprocess.Popen([str(exe), "-hide_banner", "-nostdin", "-y", *map(str, args)], stderr=subprocess.PIPE, text=True, errors="replace")
    tail, last, begun = [], 0.0, time.time()
    buffer = ""
    while True:
        chunk = proc.stderr.read(256)
        if not chunk:
            break
        buffer += chunk
        *lines, buffer = re.split(r"[\r\n]", buffer)
        for line in lines:
            if line.strip():
                tail = (tail + [line.strip()])[-12:]
            m = re.search(r"time=(\d+:\d+:[\d.]+)", line)
            if m and total and tell and time.time() - last > 1:
                last, share = time.time(), min(0.999, seconds(m[1]) / total)
                tell(share, (time.time() - begun) * (1 - share) / share if share > 0.01 else None)
    if proc.wait():
        raise SystemExit("ERROR: ffmpeg: " + " | ".join(tail[-3:]))


def have(cmd):
    return any(os.access(os.path.join(p, cmd), os.X_OK) for p in os.environ.get("PATH", "").split(":"))
