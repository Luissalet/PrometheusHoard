"""Examples and a base model become a LoRA with Pygmalion's trainer. The memory of a Spark has room for the weights whole, so nothing is quantised."""
import json
import os
import random
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from taller import order

o = order()
home = o.root / "tools/kinds/train"
work = o.folder / "work"
work.mkdir(exist_ok=True)

# ---- the examples: one in twenty is kept apart to see whether it learns or only repeats
rows, wrong = [], 0
for path in o.inputs:
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            assert isinstance(row, dict) and ("messages" in row or "text" in row or {"prompt", "response"} <= set(row))
            rows.append(row)
        except (ValueError, AssertionError):
            wrong += 1
if not rows:
    raise SystemExit("ERROR: no hay ejemplos: cada línea es un JSON con messages, con prompt y response, o con text")
random.Random(o.params["seed"]).shuffle(rows)
apart = min(200, len(rows) // 20)
for name, part in (("eval", rows[:apart]), ("train", rows[apart:])):
    (work / f"{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in part), encoding="utf-8")

# ---- the base model
base = str(o.params["base"]).strip()
if base.startswith(("/", "~")):
    folder = Path(base).expanduser()
    if not (folder / "config.json").is_file():
        raise SystemExit(f"ERROR: {base} no es una carpeta con un modelo (falta config.json)")
else:
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", base):
        raise SystemExit(f"ERROR: {base} no es el nombre de un modelo de Hugging Face: autor/modelo")
    folder = o.models / "train" / base.replace("/", "--")
    if not (folder / ".ready").exists():
        o.say(0.03, f"Descargando {base}", f"Downloading {base}")
        from huggingface_hub import snapshot_download

        try:
            snapshot_download(base, local_dir=str(folder), allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model", "*.jinja"], ignore_patterns=["original/*"])
        except Exception as exc:
            raise SystemExit(f"ERROR: {base} no se ha podido descargar: {type(exc).__name__}: {str(exc)[:200]}")
        (folder / ".ready").touch()

# ---- the training
name = re.sub(r"[^\w.-]+", "-", o.title or f"{folder.name}-lora").strip("-") or "adaptador"
adapter = o.out / name
p = o.params
args = {"base_path": str(folder), "output_dir": str(adapter), "train_path": str(work / "train.jsonl"), "eval_path": str(work / "eval.jsonl") if apart else None, "method": "lora", "rank": p["rank"], "alpha": p["rank"] * 2,
        "target_modules": ["all"], "lr": p["lr"], "epochs": p["epochs"], "max_steps": p["max_steps"], "batch_size": p["batch"], "grad_accum": max(1, 16 // p["batch"]), "seq_len": p["seq_len"],
        "eval_every": 25, "save_every": 100, "gradient_checkpointing": False, "seed": p["seed"], "eval_max_examples": apart}
(work / "args.json").write_text(json.dumps(args, indent=1), encoding="utf-8")
worker = home / "engine/pygmalion_hoard/workers/train_lora.py"
env = {**os.environ, "PYTHONPATH": str(home / "site"), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "USE_HUB_KERNELS": "NO", "TOKENIZERS_PARALLELISM": "false"}
o.say(0.05, "Cargando el modelo base", "Loading the base model")
proc = subprocess.Popen([sys.executable, "-u", str(worker), "--args", str(work / "args.json")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
signal.signal(signal.SIGTERM, lambda *_: proc.terminate())
losses, evals, result, failure, last = [], [], {}, "", ""
for line in proc.stdout:
    try:
        event = json.loads(line)
        kind = event["event"]
    except (ValueError, TypeError, KeyError):
        last = line.strip() or last
        print(line.rstrip(), flush=True)
        continue
    if kind == "progress":
        losses.append((event["step"], event["loss"]))
        share = event["step"] / max(1, event["total"])
        o.say(0.06 + 0.9 * share, f"Paso {event['step']} de {event['total']}, pérdida {event['loss']:.3g}".replace(".", ","), f"Step {event['step']} of {event['total']}, loss {event['loss']:.3g}", eta_s=event.get("eta_s"))
    elif kind == "eval":
        evals.append((event["step"], event["eval_loss"]))
    elif kind == "result":
        result = event["data"]
    elif kind == "error":
        failure = " ".join(x for x in (event.get("msg"), event.get("hint")) if x)
    elif kind == "log":
        print(event.get("msg"), flush=True)
if proc.wait() or not result:
    raise SystemExit("ERROR: " + (failure or last or "el entrenamiento no ha terminado"))


def curve(path, width=960, height=520):
    """The loss of every step, and of the examples kept apart: whether it is still learning is seen at a glance."""
    from PIL import Image, ImageDraw, ImageFont

    k = 2
    img = Image.new("RGB", (width * k, height * k), (38, 39, 41))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 13 * k)
    except OSError:
        font = ImageFont.load_default(13 * k)
    every = [v for _, v in losses + evals]
    low, high = min(every), max(every)
    pad = (high - low or 1) * 0.08
    low, high, steps = max(0, low - pad), high + pad, max(1, losses[-1][0])
    left, top, right, bottom = 62 * k, 44 * k, (width - 24) * k, (height - 40) * k
    spot = lambda s, v: (left + (right - left) * (s - 1) / max(1, steps - 1), bottom - (bottom - top) * (v - low) / (high - low))
    for i in range(5):
        v = low + (high - low) * i / 4
        y = spot(1, v)[1]
        d.line([(left, y), (right, y)], fill=(58, 60, 63), width=k)
        d.text((left - 10 * k, y), f"{v:.2f}", font=font, fill=(150, 152, 156), anchor="rm")
    for s in sorted({1, max(1, steps // 2), steps}):
        d.text((spot(s, low)[0], bottom + 12 * k), str(s), font=font, fill=(150, 152, 156), anchor="mt")
    window = max(1, len(losses) // 40)
    smooth = [(s, sum(v for _, v in losses[max(0, i - window):i + window + 1]) / len(losses[max(0, i - window):i + window + 1])) for i, (s, _) in enumerate(losses)]
    if len(losses) > 1:
        d.line([spot(*x) for x in losses], fill=(110, 94, 58), width=k)
        d.line([spot(*x) for x in smooth], fill=(240, 184, 77), width=3 * k, joint="curve")
    if len(evals) > 1:
        d.line([spot(*x) for x in evals], fill=(120, 170, 214), width=2 * k)
    for x in evals:
        cx, cy = spot(*x)
        d.ellipse([cx - 4 * k, cy - 4 * k, cx + 4 * k, cy + 4 * k], fill=(120, 170, 214))
    d.text((left, 14 * k), "Entrenando", font=font, fill=(240, 184, 77))
    if evals:
        d.text((left + 110 * k, 14 * k), "Con ejemplos que no ha visto", font=font, fill=(120, 170, 214))
    img.resize((width, height), Image.LANCZOS).save(path)


if losses:
    curve(o.out / "perdida.png")
final = result.get("final_eval_loss") or result.get("final_loss") or 0
spent = result.get("time_s", 0)
took = f"{spent:.0f} s" if spent < 90 else f"{spent / 60:.0f} min"
n = result.get("examples", len(rows))
o.done(f"{n} ejemplos en {took}, pérdida {final:.3g}".replace(".", ",") + (f"; {wrong} {'línea no valía' if wrong == 1 else 'líneas no valían'}" if wrong else ""), f"{n} examples in {took}, loss {final:.3g}" + (f"; {wrong} {'line was' if wrong == 1 else 'lines were'} no use" if wrong else ""),
       main=f"{name}/adapter_model.safetensors", preview="perdida.png" if losses else "", base=base, **{key: result.get(key) for key in ("steps", "final_loss", "best_eval_loss", "final_eval_loss", "tokens_seen", "trainable_params", "peak_gpu_mb", "time_s")})
