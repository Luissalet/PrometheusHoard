# Prometheus's Hoard

Runs a small cluster of NVIDIA DGX Spark computers from a Windows PC: live status, files, models, recipes and power for every Spark in one window.

![Sparks](docs/screens/equipo.png)

## What it is

In **Models → Compare recipes**, filter by name, service type, Spark and minimum context in tokens. You can limit the results to running or ready recipes. Each card shows required memory per Spark and requests running and queued on affected servers. Refresh to repeat the check or open a recipe to inspect its load estimate.

From **Serving**, copy a server's family address or open its incident history. Search names, errors and notes, or filter for unreviewed incidents. Incident details show nearby GPU events. Drafts survive in-app navigation until you reload or close the tab. If another session changes the review, check the saved version before continuing with your draft.

Each Spark appears as a drive in a file explorer. Its GPU, CPU, unified memory, power, disks and network are on a live panel, the models on its disks are listed and downloaded, models are loaded and unloaded through recipes, and every Spark can be locked, put to sleep, shut down, restarted or woken from the same window.

It is one app of the Hoard family. Run it on its own or from the Hoard Hub. It publishes the running model endpoints for Faustus and exposes its tools to MCP clients.

## What it does

**Cluster status**
- **Sparks**: the first page. What needs a person comes first (outages, heat, GPU errors), then which model answers, how fast and with how many requests, what is scheduled and when the model comes back, and one row per Spark with GPU, temperature, unified memory, CX7 network, disk and the models it serves. The menu of each row turns it into a workshop, opens its history, files or desktop, and locks, suspends, restarts or shuts it down. The page of a Spark has large charts, use per core, processes, containers, detected inference servers and network interfaces.
- **Network between the Sparks**: a manual read of cached link state, speed and MTU per interface, with detected destination addresses for each direction of a pair. Verifying connectivity or measuring throughput requires a separate test.
- **History**: per-minute samples kept for 90 days by default. Charts show GPU use, unified memory, temperature and power over 1 h to 30 days for all Sparks or one, with a crosshair, gaps and outages. The API also returns CPU history. The summary shows energy per Spark in kWh and, with a price set, the cost.
- **Alerts**: repeated probe or model health failures open an incident after a configurable delay (90 seconds by default). Active incidents appear in a banner and History lists outages with start time and duration. With the Hub connected, the app publishes events and can send notifications. Powering a Spark off, restarting it or putting it to sleep from the app marks the resulting outage as expected. Open an incident from alerts or History to compare per-Spark metrics before, during and after the outage and follow overlapping incidents on the same Sparks. History distinguishes recovery from loss of tracking. On the first page, open an incident to save a follow-up note and mark it reviewed. That review remains available under Past when the affected node or server recovers. Save and publish note sends the note to central memory as a procedure whose family address opens the incident.
- **Heat**: one answer for long runs from the GPU temperature of the Sparks (`thermal_status`, `GET /api/thermal`): `go`, `slow` (from 88 °C, or when the GPU lowers its clocks because of heat: one piece of work at a time) or `pause` (from 92 °C: start nothing). It returns to `go` after two minutes at 82 °C or less. The three temperatures are settings. A hot Spark opens an incident; the app never stops a server or a job by itself.
- **GPU errors**: by default, the app reads new kernel messages from enabled Sparks every minute and keeps reports of NVIDIA Xid, full-chip reset and GSP failures, flagged on the first page and listed in Serving. Hub notifications are configurable. The watcher only reports errors.

**Serving**
- **Serving**: live figures for running inference servers that publish vLLM, SGLang or llama.cpp metrics: generation and prompt-reading tokens per second with a ten-minute chart, requests running and waiting, KV cache use, tokens per step and acceptance of speculative decoding, median and 95th percentile of time to first token and between tokens, preemption warnings, tokens served so far and the base URL ready to copy.
- **Chat for Faustus and the Hoards** in Serving shows the default recipe, its availability and the first chat server on offer. Copy the URL and model name, refresh the reading or choose another chat recipe in Settings. Each app may have its own preference. The API and the `endpoints` tool return this information in `chat`.
- **Request routing** in Serving: one OpenAI-compatible URL, `<this app>/router/v1`, for every model served by more than one server (several Sparks, or a Spark and a llama.cpp, vLLM or Ollama server on the PC). Each request goes to the replica with the lowest score: three points per request waiting, one per request running or already sent by the router, up to two for a full KV cache and up to one and a half for a busy GPU. When a replica cannot be reached or answers 5xx before sending anything, the next one takes the request and the failed one is skipped for 30 seconds. The panel lists each model's replicas with their score and reasons, requests sent and failed and the latest choices. Add servers outside the Sparks under **Replicas outside the Sparks** (name, `/v1` base URL, model names and, optionally, the name the server expects). With **Offer to Faustus and the Hoards** on *Only with 2+ replicas* (the default), `GET /api/endpoints` lists the router first for those models, so Faustus and the family use it with no change on their side. The `router_pick` tool returns the best endpoint for a model and `router_status` the routing table.
- **Model queue**: one address (port 8887) in front of the default chat model for Faustus, the Hub, the apps and the agents, already in the catalogue. A person goes in at once; background answers are paused and go on from the same word; equal requests share one answer; each one is told its place and time; what each app and function spends per day, and what was kept of it, is counted, and any of them can be slowed down, left for the night or stopped. With the model unloaded whoever is waiting is told at once and the rest wait. See [the model queue](docs/QUEUE.md).
- **Clients** of each server, taken from the container's access log and, on this PC, from the operating system's connection table, with names you can edit.
- **Speed**: a measurement you start explicitly (it asks first) that runs at 1, 8, 16 and 64 concurrent streams with unique prompts and reports aggregate and per-stream tokens per second, first-token p50 and p95 and failed requests. The last 20 results per server are kept, and **Compare measurements** compares two saved cards level by level.
- **Capacity**: the context the server accepts, the KV pool in tokens and what the recipe recorded as verified.

**Workshop**
- A Spark serves the model or it is a **workshop**: free hands for agents and heavy work. Turning into a workshop says who is using the model, unloads it and prepares the machine; going back warns, stops what is left, frees the memory, loads the same recipe and checks that it answers; if there were several models, they all come back. It can be scheduled for a time. It can come back by itself at a time, when the work is over or as soon as somebody asks for the model, and some Sparks can be a workshop while another model runs on the rest.
- **Heavy jobs** in a queue, without an agent: 3D mesh from a picture, pictures, transcription, video with the GPU's encoder, Blender renders, slicing, training an adapter for a language model and your own scripts, with progress, files and cancel. Each kind installs itself the first time. See [workshop](docs/WORKSHOP.md).

**At a time**
- Any recipe loads or unloads when you say (07:00, in two hours, a given day), optionally unloading first whatever uses those Sparks. If they are a workshop it warns and closes it first. The time can be moved or cancelled.
- It is saved and goes on after the app restarts. What cannot be done yet (a Spark that is off, memory still in use) is tried again every minute for 45 minutes; then you are told and it stays on the first page with Retry.

**On the phone**
- Four destinations at the bottom (Sparks, Workshop, Models, Serving) and the rest in the menu. Dialogs come up from the bottom, within reach of the thumb. What the watch could not mend is the first thing on the first page. Install it from the browser; it travels compressed.
- With no network it opens with the last reading and says what time it is from. Actions on the Sparks are off until the network returns: none is kept for later.

**Files and models**
- **Files**: an explorer with every Spark as a drive: address bar, history, search, details and icon views, hidden files, preview of text, JSON, PDF, images, video and audio, in-place editing of text files, upload by drag and drop, download, new folder and file, rename, cut/copy/paste, properties and a trash per Spark with restore. The explorer limits ordinary file edits to the SSH user's home. Transfers to other Sparks use CX7 when available and the LAN otherwise.
- **Models**: what is loaded now with its OpenAI-compatible URL; recipes with Load, Unload and Restart; models on each disk with size, architecture, quantisation and context; downloads from Hugging Face with optional file patterns and gated-model access configured in Settings; resumable rsync copies between Sparks over CX7 or the LAN, with an optional destination folder. Track job progress, filter by Spark and state, open details and logs, or cancel a running job.
- **Recipes**: a folder with `recipe.json` and the scripts that start and stop a server (`start.sh`, `stop.sh`, optional `health.sh` and `logs.sh`). **Check load** shows free memory and any shortfall per Spark, identifies conflicting recipes and external servers and flags conflicts with the default chat recipe. It uses the latest readings without reserving resources. Loading copies the folder to each Spark it uses, starts it as a detached job and waits until the head answers on its port; conflicts with another loaded recipe are reported and the other can be unloaded first. Two recipes can serve the same model name on the same Sparks and port (two checkpoints of one model): only the one that was loaded is shown as running, and loading the other replaces it. Measured recipes show input tokens, generation speed, time to first token and retrieval results from their recorded data.
- **Recovery**: after a report of a structural problem, the app can reload a managed recipe if each of the two completed canary runs confirms a structural failure and fresh metrics show the server is idle. The reload uses the principal-model lock and a Hub lease. See [recovery](docs/recovery.md).

**With nobody around**
- **The house**: asks every service of the family and the model for real, restarts what hangs, loads the model again when it does not answer or writes nonsense, and brings everything back after a power cut. It calls the phone only when a person is needed, with the button to press, and away from home sends one line a day. See [the house](docs/HOUSE.md).
- **Brake against heat**: a small program inside each Spark lowers its clocks as the board gets hot, and pauses the heavy work of the workshop in the last step, before the machine switches itself off.
- **Relay**: if the Spark of Faustus goes off and nobody can press its button, another one goes on after ten minutes with a copy a few seconds old, and when the first one is back it brings home what was written meanwhile. The Hub and its apps go too while they are on a trip there. There are never two at once: before starting, each one asks the others who is in charge. It can be rehearsed without touching anything real, and moved from one to another on purpose. Details in [the relay](docs/RELAY.md).
- **Relay**: if the Spark of Faustus goes off and nobody can press its button, another one goes on after ten minutes with a copy a few seconds old, and when the first one is back it brings home what was written meanwhile. There are never two at once: before starting, each one asks the others who is in charge. It can be rehearsed without touching anything real, and moved from one to another on purpose. Details in [the relay](docs/RELAY.md).
- **Nightly copy**: the data of the apps that live on a Spark goes to another one, only what changed, and each copy is proved by rebuilding its databases. An app goes back to any of the last nights and what there was is kept beside it.
- **Before leaving** (`house_ready`): what has to be true to go away, measured at that moment, and what to do about what is not.

**Power and desktop**
- Lock, sleep, shut down and restart one Spark or all of them. Waking uses wake-on-LAN with the wired MAC address learnt while the Spark was on. Before sleep, shutdown or restart, the app attempts to unload the affected deployments by default.
- **Desktop**: from a Spark's page, open and control its XFCE session on a virtual screen over VNC, including from a mobile browser. The built-in noVNC client supports fullscreen, resizing and two-way clipboard for text and images when the browser grants access. Installation is a confirmed job. Drop files on the viewer to upload them to the Spark. The session stops after 30 minutes without a viewer by default.

**Endpoints for other programs**
- `GET /api/health` identifies the service, and `GET /api/overview` returns the live cluster status. `GET /api/endpoints` lists running inference servers, with the configured default chat recipe first when available. `GET /api/serving` returns serving figures and clients. `GET /api/history` and `GET /api/alerts` expose metric history and incidents.

## Run it

Use Python 3.11 or later.

Windows:

```powershell
git clone https://github.com/Luissalet/PrometheusHoard.git
cd PrometheusHoard
python -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
venv\Scripts\python -m prometheus_hoard   # http://127.0.0.1:5205
```

Linux and macOS:

```sh
git clone https://github.com/Luissalet/PrometheusHoard.git
cd PrometheusHoard
python3 -m venv venv
venv/bin/python -m pip install -r requirements.txt
venv/bin/python -m prometheus_hoard   # http://127.0.0.1:5205
```

Open the URL printed at startup. The launcher listens on loopback by default and opens a browser with `--browser`. Use `--no-browser` or `HOARD_NO_BROWSER=1` to suppress opening it. The interface defaults to Spanish (Spain) and saves your choice of Spanish or English. You can install it from a supported browser.

The app reads the host computer's SSH configuration (`~/.ssh/config` and its `Include` directives). In Settings each Spark can have a different address or a jump host. The remote helpers use `python3` on the Spark. If the Hub has moved Prometheus to a Spark, use the Hub to bring it back before launching the PC copy.

| Setting | What it controls |
| --- | --- |
| `PROMETHEUS_PORT` / `--port` | Preferred port (default 5205). If another service occupies it, the launcher picks a free port unless `PORT_STRICT=1` is set. |
| `PROMETHEUS_DATA_DIR` / `--data-dir` | Settings and app state. Defaults to `data/` in a checkout. |
| `PROMETHEUS_ALLOWED_HOSTS` / `--host` | Extra allowed request hosts (comma-separated) and, separately, the listen address. |
| `PROMETHEUS_SSH_DIR` | SSH configuration directory. Defaults to `~/.ssh`. |
| `PROMETHEUS_RECIPES_DIR` | Initial recipes folder when a folder has yet to be saved in Settings. |
| `PROMETHEUS_FAKE=1` | Simulated cluster with three Sparks on fresh settings, without SSH. Use a separate data directory for the demo: it stores demo files and replaces the recipes-folder setting there. |

## Connect to Faustus and the Hoard family

**Family addresses.** `faustus-plugin.json` declares `x-family.open`, so the Hub's palette and search open the exact item: `hoard://prometheus/job/<id>` opens the job's detail (`/#/modelos?s=jobs&job=<id>`), `hoard://prometheus/node/<id>` the Spark's page (`/#/spark/<id>`), `hoard://prometheus/history/<id>` its history (`/#/historial/<id>`) and `hoard://prometheus/incident/<id>` the incident in Cluster; `hoard://prometheus/procedure/<id>`, the address of a published incident note, opens the same incident. Recipes, remote desktops and individual files and folders also have family addresses. Spark, recipe and incident details show related items from central memory. Family addresses in recipe notes and job logs can be opened through the Hub.

- **In the family**: `x-family.materials` declares Sparks, recipes, running models, incidents and what is scheduled. Look at them with Space, find them with Ctrl K and export them from any app: a whole recipe as Markdown, the last 24 hours of a Spark as CSV, a plan as a calendar entry. A file from another app is copied to a Spark (`~/Recibidos`) and a text is saved as the note of an incident.
- **Proposals**: an agent's changes to a recipe (its fields and scripts) or to the note of an incident can wait apart; they show in place and are kept, discarded or undone one by one. Loading a model as a proposal does not load it until it is kept.
- **MCP**: `python mcp_server.py` runs the stdio bridge for the app tools. `faustus-plugin.json` describes it for Faustus and the Hoard Hub. The bridge reads the catalogue at `GET /api/agent/tools` and calls `POST /api/agent/call` with the app's Bearer token. Set `PROMETHEUS_URL` for a different loopback URL and `PROMETHEUS_TOKEN_FILE` or `PROMETHEUS_TOKEN` to override the token source. For an isolated instance, give the bridge the same `PROMETHEUS_DATA_DIR` and set `PROMETHEUS_PORT` or `PROMETHEUS_URL` to match the server. Set `PROMETHEUS_BRIDGE_AUTOSTART=0` to require an already running app.
- **Confirmation**: `confirm=true` is required for permanent deletes, emptying the trash, deleting a model, shutdown/restart/sleep, shell commands, desktop installation and running a speed measurement.
- **Tool groups**:

| Area | Tools |
| --- | --- |
| Status | `sparks_overview`, `spark_status`, `spark_history`, `metrics_history`, `alerts`, `thermal_status`, `xid_events`, `fabric_status`, `endpoints` |
| Incidents and family | `incident_context` (metrics and overlapping outages), `incident_review` (save the follow-up note and the reviewed mark), `incident_publish` (send the saved note to central memory as a procedure), `family_related` (items related to a saved Spark, recipe or incident) |
| Serving | `serving_stats`, `router_pick`, `router_status`, `client_name_set`, `speed_card`, `speed_card_run` |
| Deployments | `deploy_options`, `deploy_preview`, `deploy_start`, `deploy_stop`, `deploy_restart`, `deployments`, `deploy_logs`, `deploy_report_issue`, `deploy_recovery_status`, `recipes_list`, `recipe_write` |
| At a time | `plans_list`, `deploy_at`, `plan_change`, `plan_cancel`, `plan_retry` |
| Workshop | `workshop_status`, `workshop_plan`, `workshop_open`, `workshop_close`, `workshop_return`, `workshop_cancel`, `workshop_need_model`, `workshop_hold`, `workshop_release`, `workshop_kinds`, `workshop_task_start`, `workshop_tasks`, `workshop_task_get`, `workshop_task_cancel`, `workshop_task_retry`, `workshop_task_remove` |
| Model queue | `model_queue`, `model_spend`, `model_pace`, `model_cancel`, `model_served` |
| Models and jobs | `models_list`, `model_download`, `model_copy`, `model_delete`, `jobs_list`, `job_get`, `job_cancel`, `hf_token_set` |
| Files | `files_list`, `files_search`, `file_info`, `file_read`, `file_write`, `file_rename`, `files_copy`, `files_move`, `files_transfer`, `file_receive`, `files_delete`, `folder_create`, `trash_list`, `trash_restore`, `trash_empty` |
| Power and desktop | `power`, `spark_exec`, `desktop_status`, `desktop_start`, `desktop_stop`, `desktop_install`, `desktop_clipboard_get`, `desktop_clipboard_set` |
| The house | `house_status`, `house_act`, `house_ready`, `house_hold`, `house_reload_model`, `house_copy_now`, `house_copies`, `house_restore`, `house_boot_copy`, `house_install`, `house_uninstall`, `house_phone_test`, `house_phone_seen` |
| Settings | `settings_get`, `settings_set` |

- **Copilot**: a floating Faustus button opens the assistant in a side panel. It is told which Spark, deployments and settings are open and any unsaved fields (the model-hub token and file contents are never sent); the view reloads in place after each turn and settings send only the fields you changed (`nodes_patch`, `nodes_remove`).
- **Hub**: the app publishes `prometheus.alert.spark_down`, `prometheus.alert.spark_up`, `prometheus.alert.server_down`, `prometheus.alert.server_up`, `prometheus.alert.spark_hot` and `prometheus.alert.spark_cool`. Managed recovery uses a Hub lease. Set `HOARD_HUB_URL` to point to a specific Hub.
- **Central memory**: the manifest's `x-knowledge` block tells the family's central memory what this app knows: it writes `procedure` (published incident notes), emits the `prometheus.alert.*`, `prometheus.job.done` and `prometheus.node.online`/`offline` events, and its catalog may read the `minutes` table of `history.sqlite3`. See the Hub's docs/KNOWLEDGE.md.
- **Skills**: the manifest requests `cluster-model-serving`, `deployment-patterns`, `docker-patterns` and `performance-optimization`. When the skill shelf has entries, the bridge offers them as prompts and adds `skills_list`, `skill_read`, `skills_library` and `skills_assign`. A shelf served by the app also exposes `skills_refresh` through HTTP and MCP. `HOARD_SKILLS=0` disables the shelf and `HOARD_COPILOT=0` disables the copilot.

## Limits

- A server started outside a recipe cannot be unloaded from here: its Spark does not become a workshop until it is stopped where it was started.
- This app does what is scheduled, so it has to be running then. If it was stopped, it does it when it starts.
- Live serving figures come from vLLM, SGLang or llama.cpp metrics. Servers that lack those metrics are listed with a status explaining why the figures are unavailable. About 15 minutes of chart samples are kept in memory, so charts start empty after a restart.
- One client address is one device. Programs on other computers share that device's entry, and requests through a proxy appear under the proxy's address. Token totals derive from sampled server counters and persist across app restarts.
- The speed measurement competes with whatever else uses the model, and a server that rejects `ignore_eos` may end some streams early.
- The remote desktop is a VNC session of its own, not the Spark's console: no 3D acceleration or audio, and what is open in it closes when it stops. Installing it needs passwordless `sudo` for `apt-get`.
- Shutdown, restart and sleep need passwordless `sudo` (or a polkit rule) on the Sparks; wake-on-LAN needs it enabled in the firmware.
- Recipes run their own setup scripts. Downloads from the file explorer are per file.

## Project layout

| Path | Contents |
| --- | --- |
| `prometheus_hoard/` | Python server: cluster, files, models, recipes, serving, speed card, history, alerts, desktop, power, agent tools |
| `prometheus_hoard/static/` | Built interface (source in `client/`) |
| `mcp_server.py` | Stdio MCP bridge |
| `prometheus_hoard/modelq/` | The model queue |
| `docs/` | Architecture, model queue, workshop, recovery, screenshots |
| `tests/` | pytest suite |

Install the Python development dependencies with `python -m pip install -e ".[dev]"` for the backend tests. The UI build uses the development dependencies in `package.json`. For UI development, `npm run client` serves the client on `VITE_PORT` (5173 by default) and proxies API requests to `PROMETHEUS_PORT` (or `PORT`, then 5205).

```
python -m pytest           # backend, against the invented cluster
npx vite build             # interface into prometheus_hoard/static
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

<details>
<summary>Screens</summary>

![Workshop](docs/screens/taller.png)
![Sirviendo](docs/screens/sirviendo.png)
![Archivos](docs/screens/archivos.png)
![Modelos](docs/screens/modelos.png)
</details>

MIT licence.

The read-only `prometheus_link_health` tool returns the app ID and its HTTP status with an authenticated, argument-free call without consulting cluster data or SSH.
