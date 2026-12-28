# The workshop

A Spark is for the language model or it is a workshop: free hands for agents that work over SSH and for heavy jobs. `prometheus_hoard/workshop/` moves it from one to the other and says, measured, which one it is now.

## Modes

`GET /api/workshop` (tool `workshop_status`) gives one `mode` per Spark:

| Mode | How it is known |
| --- | --- |
| `model`, `loading`, `unloading` | a deployment holds it, or a server started elsewhere answers on it |
| `workshop` | it was opened and no model is on it |
| `preparing`, `closing` | the change under way includes it |
| `free` | no model, and nobody opened it; `working` counts what is going on there all the same |
| `offline` | it does not answer |

`doing` lists what runs in its workshop folder (`workshop_dir`, `~/work`): agents that said so (`workshop_hold`), heavy jobs and anything else, read from the processes (`remote/workshop.py`): processor, memory, GPU, ports. Only processes that live in that folder are ever listed or stopped; those of a container count as the task whose folder it has mounted. A model server started inside a workshop is work, not the model of the house.

`work` says whether jobs keep coming to that Spark: `pieces` it is on, how many jobs are `running` and `queued` for it, how the `last` one ended and `waiting_s`, the seconds without any. Whoever sends one after another pauses for seconds, two or three minutes at most, so from ten minutes on (`LATE_S`), with no agent nor program at work there, `late` is true: nobody is looking at a result, the Spark is unattended. A job titled `project | piece | step` is told in its parts (`said_in`); the name of the Spark at the end is left out. `cpu` is of the whole machine, over its `cores`: much of the heavy work (Blender, slicing, meshes) never touches the GPU.

## Opening and closing

1. `workshop_plan {action: "open"}` says what is unloaded, who used it in the last minutes, how many requests are running, which Sparks are left without a model and which recipes fit on the rest (`rest`).
2. `workshop_open {nodes, rest, returns, expected}` unloads, runs `workshop/assets/provision.sh` on every Spark (idempotent, with a version; everything goes in `~/work/tools`, without root) and leaves a doorbell on the model's port: a small server that answers `503` with `Retry-After` and when the model comes back, and counts who asked. A Spark that is not prepared yet takes the tools from one that is. With `at` (`23:00`, `+2h`) it is done then: a plan of kind `open`, also after a restart of the app.
3. `workshop_close {recipe, grace_s}` writes the notice (`~/work/.aviso.json`), waits while something is working, stops what is left in the folder (never a service of the machine, whatever it runs with), gives the memory back, loads the recipe and asks it a question. It is `done` only after an answer. Files, copies and results stay on disk. A recipe that `rest` put on the other Sparks is unloaded when the model needs them. When several models were loaded, the one with more Sparks comes back first and the rest after it (`also` in the plan; `only` leaves them out); one that does not load is notified and does not undo the others.

   `workshop_close {load: false, nodes}` closes only the workshop of those Sparks and loads nothing: the same warning, what is left stops, the cores go back and they are `free`. The model can still come back, and the doorbell goes on answering. `workshop_plan {action: "leave", nodes}` says before what stops and how long it takes.

`returns` brings the model back by itself: `at` ("07:00"), `idle` with `idle_min`, or `demand` (as soon as a person needs it: `workshop_need_model`, or a request to the doorbell without `X-Hoard-Origin: background`). A return that fails is tried again three times, five minutes apart, and notified. A close cut by a restart of the app is taken up again.

Loading a recipe from any other place works too: `Recipes.make_room` takes the doorbell off its port first. `deploy_start` answers `conflict` while something is working in the workshop of those Sparks, with what it is; `stop_conflicts` goes ahead.

How long loading takes is learned from every load, also from the last one that `deploy_start` made. Until there is one, `"load_s"` in `recipe.json` gives the first estimate.

## Limits

A Spark with its GPU at full clock and every core at full switches itself off, so a workshop has limits. They are settings; the shares of cores end when the model comes back.

| Setting | Value | What it does |
| --- | --- | --- |
| `workshop_cores` | 9 | cores for everything the person's user runs there (`CPUQuota` of its slice) |
| `workshop_cores_gpu` | 4 | the same while the GPU works, or when it is getting warm |
| `workshop_cut_c` | 82 °C | the GPU jobs of the workshop are paused (nothing is lost) and two cores are left until it is 8 degrees cooler |
| `workshop_board_cut_c` | 97 °C | the same for the hottest sensor of the board: at 105 the machine shuts itself down |
| `workshop_gpu_mhz` | 2200 | ceiling of the GPU clock: without one its peaks of power switch the machine off. It is checked on the machine before every job that uses the GPU, and without it the job waits and says why. It stays afterwards, and a machine with its own service for it keeps that one; 0 leaves it alone |
| `workshop_agents_max` | 16 | agents at once on one Spark; `workshop_hold` refuses the next one and says where there is room |
| `workshop_reserved` | `auto` | Sparks never offered: the one where this app runs, with the services of the house |

`remote/guard.py` keeps the first three on the Spark itself, as a service of the system, so they hold with this app closed; a Spark with the guard of an earlier version gets today's by itself. The containers of the jobs run outside the person's cores: each has the limit it was started with, and in the stop for heat they get the two cores among them until it is cooler. The queue adds its part: a GPU job and a heavy one on the processor never share a Spark, and nothing begins on a hot one. Commands that are heavy on the processor go behind `pesado` (on the path of the workshop), which lets a few run at once and queues the rest.

## Heavy jobs

`workshop_task_start {kind, inputs, params, node}` queues one. It waits for a Spark that is a workshop and has room (one GPU job per Spark, memory and cores counted); when none is, one without a model is opened for it, never a reserved one, and nothing is unloaded. Its files are carried there, the kind is installed the first time and it runs as a detached job. Programs and weights that another Spark already has are brought from it. A job that did not fit in memory waits and tries again.

A job that has ended frees its cores even when its files cannot be read: after three minutes of asking (`UNREAD_S`) it is told as failed, with the reason. Links that lead nowhere are not files.

Inputs: `{upload}` from `POST /api/workshop/files`, `"spark2:/path"`, a URL, or `{name, b64}`.

| Kind | What it does | GPU |
| --- | --- | --- |
| `mesh` | 3D mesh with materials (GLB, STL) from a picture, with Vulcan's engine and TRELLIS.2 | yes |
| `image` | pictures from a text or from reference pictures, FLUX.2 klein 4B | yes |
| `transcribe` | text and subtitles, Whisper large-v3-turbo | yes |
| `video` | H.264, H.265 or AV1 with the GPU's encoder | encoder |
| `render` | picture, turntable or animation with Blender 4.0 (Ubuntu's build has no GPU support on ARM64: it uses the 20 cores) | no |
| `slice` | G-code, time and grams with OrcaSlicer and its profiles | no |
| `train` | a LoRA for a language model from examples in JSONL, with Pygmalion's trainer; its base model stays in `models/train` | yes |
| `script` | a bash script with `$IN` and `$OUT` | if it says so |
| `app` | the worker of an app, sent with its code (below) | if it says so |

### A new kind

A folder in `workshop/kinds/<id>/`:

- `kind.json`: `name`, `gives`, `inputs {min, max, accept, label}`, `params` (`text`, `int`, `number`, `bool`, `choice`, `json`), `needs {gpu, memory_gb, cores, env}`, `install {gb, what}`, `shares` (folders of `tools/` another Spark can give). `status: "no"` with `why_not` for one that does not run here.
- `run.py task.json`: `from taller import order`; `o.inputs`, `o.params`, `o.out`, `o.models`; `o.say(0.4, "es", "en")` as it goes; `o.done("es", "en", main=…, preview=…, figure=…)`.
- `install.sh` when it needs programs or weights: `$T` is `~/work/tools`, `$PY` the environment's Python, `$K` the kind's files. The environment (`needs.env`) is a list in `kinds/_envs/`.

### Work of another app

An app sends its own worker through `hoard_link/workshop.py`: the same program it runs on the PC's GPU, its code as a package, its files and its arguments; the output folder comes back. `{python}`, `{code}`, `{in}`, `{out}` and `{models}` are replaced on the Spark. To ask for one of the kinds above instead, `workshop.run_kind("mesh", [picture], {…}, out=folder)`: Vulcan's generation from a picture works so. A line `@@{"progress": 0.4, "es": "…", "en": "…"}` on its output is its progress.

## The page

In Prometheus it is the **Workshop** section (`#/taller`): the Sparks, the windows to turn them into a workshop, go back to the model or close one, the return time, scheduled openings and the heavy work. `?go=open&nodes=spark2` and `?go=close&recipe=<recipe>` arrive with the window open. A scheduled load on a workshop goes through `Workshop.close`.

`workshop/ui/workshop.js` is a separate module without dependencies, served at `/workshop/ui.js`: `mount(element, {lang, call, upload, link, parts})`, for the Hub to mount. It needs the family theme on the page.

## State

`<data>/workshop.json` (Sparks opened, operation, return, holds, times learned) and `<data>/workshop-tasks.json`; uploads wait in `<data>/workshop/in` until they are carried. On the Spark: `~/work/.taller.json` (version and tools), `~/work/jobs/<task>/{in,out}`, `~/work/tools/kinds/<id>`.
