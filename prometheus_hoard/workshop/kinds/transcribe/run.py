"""Audio or video to text with its times: Whisper large-v3-turbo on the GPU, in windows cut at the quietest moment."""
import json
import os
import subprocess
import time

os.environ["HF_HUB_OFFLINE"] = "1"
import numpy as np
import torch
from transformers import pipeline

from taller import order, probe

RATE, WINDOW = 16000, 300


def listen(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(RATE), "-"], capture_output=True)
    if raw.returncode or not raw.stdout:
        raise SystemExit(f"ERROR: {path.name} has no sound that can be read: " + raw.stderr.decode("utf-8", "replace")[-200:])
    return np.frombuffer(raw.stdout, dtype=np.float32)


def windows(sound):
    """(start, end) samples of about five minutes, ended where it is quietest so no word is cut."""
    start, size = 0, WINDOW * RATE
    while start < len(sound):
        end = min(len(sound), start + size)
        if end < len(sound):
            step = RATE // 20
            tail = sound[end - 20 * RATE:end]
            loud = np.abs(tail[: len(tail) // step * step]).reshape(-1, step).mean(1)
            end = end - 20 * RATE + int(np.convolve(loud, np.ones(6) / 6, "same").argmin()) * step
        yield start, end
        start = end


def clock(t, comma=","):
    ms = max(0, round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{comma}{ms % 1000:03d}"


o = order()
o.say(0.04, "Cargando el modelo", "Loading the model")
listener = pipeline("automatic-speech-recognition", model=str(o.models / "transcribe/whisper-large-v3-turbo"), dtype=torch.float16, device="cuda", chunk_length_s=30, stride_length_s=5)
options = {"task": "transcribe", **({"language": o.params["language"]} if o.params["language"] else {})}
lengths = [probe(p)["duration"] for p in o.inputs]
total, heard, begun, words = sum(lengths) or 1, 0.0, time.time(), 0
for path in o.inputs:
    sound, rows = listen(path), []
    for a, b in windows(sound):
        res = listener({"raw": sound[a:b].copy(), "sampling_rate": RATE}, batch_size=16, return_timestamps="word" if o.params["words"] else True, generate_kwargs=options)
        for c in res["chunks"]:
            s, e = c["timestamp"]
            s = (s or 0) + a / RATE
            rows.append({"start": round(s, 3), "end": round((e + a / RATE) if e is not None else min(s + 2, b / RATE), 3), "text": c["text"].strip()})
        done = (heard + b / RATE) / total
        o.say(0.05 + 0.94 * min(done, 1), path.name, path.name, eta_s=(time.time() - begun) * (1 - done) / done if done < 1 else 0)
    heard += len(sound) / RATE
    single = rows
    if o.params["words"]:                       # subtitles are read by lines, not by words
        rows, line = [], None
        for w in single:
            if line and (w["start"] - line["end"] > 0.8 or len(line["text"]) > 70 or line["text"][-1:] in ".?!…"):
                rows.append(line)
                line = None
            line = {**w} if line is None else {"start": line["start"], "end": w["end"], "text": line["text"] + " " + w["text"]}
        rows += [line] if line else []
    text, last = "", None
    for r in rows:
        text += ("\n\n" if last is not None and r["start"] - last > 2.5 else " " if text else "") + r["text"]
        last = r["end"]
    words += len(text.split())
    stem = o.out / path.stem
    stem.with_suffix(".txt").write_text(text.strip() + "\n", encoding="utf-8")
    stem.with_suffix(".srt").write_text("\n".join(f"{i}\n{clock(r['start'])} --> {clock(r['end'])}\n{r['text']}\n" for i, r in enumerate(rows, 1)), encoding="utf-8")
    stem.with_suffix(".json").write_text(json.dumps({"file": path.name, "language": o.params["language"], "seconds": round(len(sound) / RATE, 2), "segments": rows,
                                                     **({"words": single} if o.params["words"] else {})}, ensure_ascii=False, indent=1), encoding="utf-8")
spent = time.time() - begun
minutes = total / 60
o.done(f"{minutes:.1f} min de audio, {words} palabras".replace(".", ","), f"{minutes:.1f} min of sound, {words} words", main=o.inputs[0].stem + ".txt",
       audio_s=round(total, 1), spent_s=round(spent, 1), words=words, memory_gb=round(torch.cuda.max_memory_allocated() / 1e9, 1))
