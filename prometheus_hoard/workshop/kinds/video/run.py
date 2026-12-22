"""Video to MP4 with the GPU's own encoder (it does not take time from what the GPU computes), or with the processor when it is not there."""
import subprocess
import time

from taller import ffmpeg, order, probe

NAMES = {"hevc": "H.265", "h264": "H.264", "av1": "AV1"}
GPU_CQ = {"high": {"hevc": 21, "h264": 19, "av1": 26}, "normal": {"hevc": 27, "h264": 25, "av1": 33}, "small": {"hevc": 32, "h264": 30, "av1": 39}}
CPU_CRF = {"high": {"hevc": 20, "h264": 18, "av1": 24}, "normal": {"hevc": 25, "h264": 22, "av1": 31}, "small": {"hevc": 30, "h264": 27, "av1": 38}}

o = order()
own = o.root / "tools/kinds/video/ffmpeg"
exe = str(own) if own.exists() else "ffmpeg"
codec, quality = o.params["codec"], o.params["quality"]
test = subprocess.run([exe, "-v", "error", "-f", "lavfi", "-i", "color=size=256x256:duration=0.2", "-c:v", f"{codec}_nvenc", "-f", "null", "-"], capture_output=True)
gpu = test.returncode == 0
facts = [probe(p) for p in o.inputs]
for path, f in zip(o.inputs, facts):
    if not f["width"]:
        raise SystemExit(f"ERROR: {path.name} has no picture that can be read")
total, past, begun, before, after = sum(f["duration"] for f in facts) or 1, 0.0, time.time(), 0, 0
for path, f in zip(o.inputs, facts):
    if gpu:
        video = ["-c:v", f"{codec}_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", GPU_CQ[quality][codec], "-b:v", 0, "-spatial-aq", 1]
    else:
        lib = {"hevc": ["libx265", "-preset", "medium"], "h264": ["libx264", "-preset", "medium"], "av1": ["libsvtav1", "-preset", 6]}[codec]
        video = ["-c:v", *lib, "-crf", CPU_CRF[quality][codec]]
    filters = [f"scale=-2:{o.params['height']}:flags=lanczos"] if o.params["height"] and (f["height"] or 0) > o.params["height"] else ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    name = path.stem + ".mp4"
    args = ["-i", path, "-map", "0:v:0", *([] if o.params["sound"] == "none" else ["-map", "0:a?", "-c:a", "aac", "-b:a", "192k"]), *video,
            *(["-tag:v", "hvc1"] if codec == "hevc" else []), "-vf", ",".join(filters), "-pix_fmt", "yuv420p", "-movflags", "+faststart", o.out / name]

    def tell(share, _left):
        done = min(0.999, (past + share * f["duration"]) / total)
        o.say(0.04 + 0.94 * done, path.name, path.name, eta_s=(time.time() - begun) * (1 - done) / done)

    ffmpeg(args, f["duration"], tell, exe=exe)
    past += f["duration"]
    before, after = before + path.stat().st_size, after + (o.out / name).stat().st_size
spent = time.time() - begun
poster = o.out / (o.inputs[0].stem + ".jpg")
subprocess.run([exe, "-v", "error", "-y", "-ss", str(facts[0]["duration"] * 0.3), "-i", str(o.out / (o.inputs[0].stem + ".mp4")), "-frames:v", "1", "-vf", "scale=640:-2", str(poster)])
mb = lambda b: f"{b / 1e6:.0f}" if b >= 1e7 else f"{b / 1e6:.1f}".replace(".", ",")  # noqa: E731
o.done(f"{NAMES[codec]}: de {mb(before)} a {mb(after)} MB", f"{NAMES[codec]}: from {mb(before)} to {mb(after)} MB", main=o.inputs[0].stem + ".mp4",
       preview=poster.name if poster.exists() else "", encoder="gpu" if gpu else "cpu", speed=round(total / spent, 1), video_s=round(total, 1), spent_s=round(spent, 1))
