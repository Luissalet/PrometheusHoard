"""Pictures from a text, or a change to the pictures given: FLUX.2 klein, four steps."""
import os
import random
import time

os.environ["HF_HUB_OFFLINE"] = "1"
import torch
from diffusers import Flux2KleinPipeline
from PIL import Image, ImageOps

from taller import order

STEPS = 4
o = order()
o.say(0.04, "Cargando el modelo", "Loading the model")
pipe = Flux2KleinPipeline.from_pretrained(o.models / "image/flux2-klein-4b", torch_dtype=torch.bfloat16, disable_mmap=True)
pipe.to("cuda")
pipe.set_progress_bar_config(disable=True)
width, height = (int(v) for v in o.params["size"].split("x"))
seed = o.params["seed"] if o.params["seed"] is not None else random.randrange(2**31)
count, begun, names = o.params["count"], time.time(), []
refs = [ImageOps.exif_transpose(Image.open(p)).convert("RGB") for p in o.inputs]
for i in range(count):
    def step(_pipe, n, _t, kw, i=i):
        share = (i + (n + 1) / STEPS) / count
        o.say(0.2 + 0.78 * share, f"Imagen {i + 1} de {count}", f"Picture {i + 1} of {count}", eta_s=(time.time() - begun) * (1 - share) / share)
        return kw
    picture = pipe(prompt=o.params["prompt"], **({"image": refs if len(refs) > 1 else refs[0]} if refs else {}), width=width, height=height, num_inference_steps=STEPS,
                   guidance_scale=1.0, generator=torch.Generator("cuda").manual_seed(seed + i), callback_on_step_end=step).images[0]
    names.append(f"imagen-{seed + i}.png")
    picture.save(o.out / names[-1])
o.done(f"{count} {'imagen' if count == 1 else 'imágenes'} de {width}×{height}", f"{count} {'picture' if count == 1 else 'pictures'} of {width}×{height}", main=names[0], preview=names[0],
       seed=seed, each_s=round((time.time() - begun) / count, 1), memory_gb=round(torch.cuda.max_memory_allocated() / 1e9, 1))
