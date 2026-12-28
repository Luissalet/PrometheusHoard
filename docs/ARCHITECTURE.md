# Architecture

`deploy_options` and `deploy_preview` use the same deployment inventory, server detection and per-Spark
readings within a request. Each running recipe or affected server has an activity entry. Gauges come
from the serving cache only when the server is up, its URL matches, the last scrape succeeded and
the sample is at most two idle intervals old (minimum 15 seconds). Unknown gauges are null.
Changing the URL clears the endpoint's sample window. The URI `hoard://prometheus/serving/{id}`
targets a card in Serving. A missing server keeps its incident history accessible.

`alerts(recipe=...)` filters server incidents before limiting results. GPU events in `incident_context`
use exact timestamps within 15 minutes either side of the incident, up to the current time. Events
without a kernel timestamp carry `observed_only`. Only event metadata is returned. The browser keeps
one in-memory draft per incident. `expected_updated` protects a review against concurrent edits under
the incident lock, with zero denoting a previously absent review. The publish action checks the returned timestamp
against the saved note snapshot before dispatching it to central memory. Stale versions return 409.

`deploy_preview` shares conflict detection and memory arithmetic with `deploy_start`. It reads deployment
health and the latest Spark measurements without reserving nodes or scheduling a deployment. Required GB
are decimal per Spark. Available bytes and the current shortfall exclude any hypothetical memory release.
A null shortfall indicates incomplete data. The recipe card includes the reading in assistant context
while expanded. The UI sends the confirmed list of recipe IDs in `expected_conflicts` when retrying
with `stop_conflicts`, including an empty list for a memory-only override. The launch rechecks the list
before registering the worker. Clients omitting the optional list retain the existing launch behavior.

`Recipes.endpoint_catalog()` serves `GET /api/endpoints` and the `endpoints` tool. The `chat` object gives
`preferred` (configured recipe or empty), `status` (automatic, missing, non_chat, verifying, unavailable,
available) and `first` (first advertised chat recipe or null). Clients can override the order. The check uses
each probe's own result, including the existing cached ownership verdict. A pending initial verification
keeps the deployment state but excludes its ports from discovery and publication. Auxiliary recipes stay
in the list after chat servers. Serving reads this snapshot on expansion, refresh and assistant updates.
`#/ajustes/chat` focuses the preference. Saving uses the normal settings patch and does not start a model.

The watcher records participating node IDs when a server incident opens. Older entries use just the
recorded head. Failed discovery, pending identity checks and startup without a verdict keep incidents
open. A server leaving the list closes its incident with `note=gone` and no recovery announcement.
`incident_context` reads local records, finds overlapping intervals sharing a node and returns family URIs.
Each metric window uses minute buckets in [start, until). The affected minutes include the start and
extend up to the first minute boundary at or after the end. Adjacent windows cover up to 15 minutes
each. A current minute may be partial. Null measurements indicate missing data. Time overlap alone
does not establish causality.

Incident follow-up is stored with each incident in alerts.json. The alert watcher owns technical start and end times. The operator owns the review state and note. The Cluster page and MCP use the same incident_review handler. The existing alerts tool returns the review alongside the incident.

CopyModelModal exposes the existing model_copy(dest) as an optional literal parent
folder. Empty omits dest; the native home-prefix adaptation and rsync semantics
are unchanged. Accepted requests/job IDs are separate from later draft edits;
closed instances cannot close a new dialog. A stable close callback preserves
autofocus through parent job refreshes. The model-copy context carries the source,
selected destinations, draft and accepted request, not an inferred resolved path.
The dialog uses the existing backend, dependencies, job metadata and stored history.

The Jobs view sends Spark/state filters to the existing jobs_list handler before
the fixed limit of 50; its Finished view alone retains the incumbent local non-running
filter, explicitly labelled. useJobHistory owns query identity and one in-flight
read per current query: identical polling/refresh requests share that promise,
while changed criteria discard older results and hide their rows immediately.
Errors keep the last reading of the same criteria and permit retry. Selected job
details close with notice when their ID leaves the returned view. The context
provider distinguishes requested/result criteria, loading/error, visible IDs and
the selected job from download drafts. No backend/schema/storage/dependency or
poll interval changes; existing 2/8s polling considers global active jobs as well.

The existing Hugging Face download modal exposes `model_download(include)` as optional literal lines. `download-request.js` trims line edges, removes empty lines and omits include when empty; it performs no file matching. The native downloader, its whole-repository expected size and job lifecycle remain unchanged. A modal-local draft snapshot keeps later edits unsent after an accepted request and prevents a closed instance from closing a later modal. Its stable close callback prevents parent job refreshes from rerunning autofocus while editing patterns; Modal and shared hooks are unchanged. The creation context exposes requested include strings with object_id null; patterns are not added to saved job.meta. FakeWorld does not simulate pattern selection, so QA proves argument/command transmission without claiming selectively materialized bytes.

Equipo's manual CX7 pair panel calls the existing `fabric_status` handler through
the normal UI API. It renders each native directional destination IP and cached
interface facts without recomputing routes or starting probes/workers. Reads
are discarded on closing, configuration-name/ID change or copilot refresh;
unmounted/older responses cannot replace a later reading. Null addresses are
unknown in that reading, not evidence of a failed link. The engine uses only
active fabric IPv4 /24 interfaces and returns the first matching destination.
No metric timestamp is returned; the UI labels its local query time separately.

Modelos/Jobs exposes `job_get` through a manually refreshed, selected-job detail.
It uses the existing default 40-line Jobs.view tail, while jobs_list keeps its
six-line summary. The UI does not infer execution start from creation, and
preserves missing values and zero exit codes. No backend, polling, job lifecycle
or MCP contract changes are required by this view.

Restart handoffs keep a stop generation through reload preflight and atomic start registration: a later accepted unload invalidates the older reload, including when that unload has already completed. Superseded restart work does not overwrite the newer stop's progress or final state.

Structural recovery: recovery.py owns reported symptoms through the existing Jobs lifecycle.
deploy_report_issue validates URL/model against a managed recipe from disk/state before network,
coordinates model:principal and a Hub lease as prometheus, confirms two structural failures, waits
for fresh idle metrics and calls Recipes.restart with a final before_stop guard. Postcanaries alone
determine recovered/unverified. recovery.json preserves deduplication, cooldown and interrupted state.
It creates no generic polling monitor. The literal manifest oracle does not execute or verify the
generated algorithm, and the canaries are not discriminatively validated on the recorded bad state.
An active restart remains supervised through cancellation and renewal failures until its lifecycle
is stable. A second callback confirms coordination and unchanged ownership/files immediately before
registering its start worker, after preflight. Missing renewal is exposed, never treated as a still-held
lease; postcheck coordination failures end unverified and cannot trigger another restart.
See [recovery scope and limits](recovery.md).

```
browser / MCP bridge / Faustus
        │  HTTP (127.0.0.1:5205)
        ▼
  main.py ─ api/ui.py (overview, endpoints, files bytes, /api/ui/call) ─ api/agent.py (Bearer, MCP)
        │
  agent_tools.py ── one catalogue of tools
        │
  services.py ── Settings · Cluster · Files · Models · Jobs · Recipes · Power · Serving · Clients
        │
  transport.py ── one paramiko SSH connection per Spark (commands + SFTP), ~/.ssh/config with Include, optional jump host
        │
  remote/*.py ── helpers run on the Spark with python3: probe, models, jobs, fsops
```

- **cluster.py**: nodes from the settings, a poller (every `poll_s` while someone looks, `idle_poll_s` otherwise), rates computed between two probes (CPU from `/proc/stat`, network from `/proc/net/dev`), a short history per Spark, and `fabric_peer_ip(a, b)`: the address of `b` on a CX7 subnet that `a` also has.
- **files.py**: SFTP explorer, home-only writes, trash with metadata (`<trash>/<id>/.prometheus-trash.json`).
- **jobs.py**: detached jobs on a Spark (`<remote_dir>/jobs/<id>/{cmd,pid,log,rc,watch}`); progress = size of the watched folder / expected bytes.
- **models.py**: inventory (folders with weights in the models folders and the Hugging Face cache), `hf download` jobs, `rsync` copies over CX7.
- **recipes.py**: recipe folders → deployments. Start: conflicts check (Sparks used by another running recipe, free memory), upload, `start.sh` per Spark in order as jobs, wait for the head's health URL. Restart (`deploy_restart`, also Modelos in Spanish/English): stop every node in reverse start order, require every stop job to succeed and the head to stop answering, refresh node memory, then invoke the normal start path with the same loaded recipe. A restart owns its full stop/start lifecycle, so a duplicate cannot cancel its reload; ordinary stop can still cancel an active start. Failed stops never trigger a load and release their ownership for a retry. Async by default, `wait=true` waits for the full cycle; `deployments` carries stopping/starting/failed progress, and detected unmanaged endpoints exclude stopping deployments. State in `data/state.json`; a recipe that answers without having been started here is shown as running (external). Readiness checks establish an answering endpoint, not semantic model quality.
- **power.py**: lock (`loginctl`), sleep/shutdown/restart (`sudo -n systemctl …`, polkit fallback), wake-on-LAN from the remembered MAC (`data/macs.json`).
- **serving.py**: live inference figures. A parser of the Prometheus text page (only `vllm:` lines, quoted labels with commas and escapes, `+Inf`, NaN; `*_created` ignored) and the `Serving` sampler, owned by `Services`. A thread refreshes the endpoint list of `Recipes.endpoints()` at most every 15 s and scrapes `<server>/metrics` (the `/v1` of the base URL dropped; 2 s timeout, an injectable text getter, `world.http_text` in the demo) every 2 s while the page or the `serving_stats` tool asked in the last 60 s (`touch`) and every 10 s otherwise; without the thread (`background=False`, the tests) the view samples on demand. Per endpoint it keeps 15 minutes of samples (counters, gauges and histogram buckets summed across label sets) and derives, over the last ~10 s, decode tokens/s (Δgeneration), prefill tokens/s (Δ(prompt − cached)), running, waiting, KV %, tokens per step (`1 + Δaccepted/Δdrafts`) and acceptance (`Δaccepted/Δdraft tokens`), both falling back to the whole life of the server and flagged `spec_cumulative`; over the last 5 min, p50/p95 of each latency histogram with Prometheus' linear interpolation (whole life when nothing moved); preemptions in the window and in 5 min; and the sparkline series (last 10 min, at most 120 points). An endpoint whose `/metrics` fails is reported with `ok=false` and the error and does not affect the others; its figures go blank after 10 s without a good scrape. `GET /api/serving` and the `serving_stats` tool return `{endpoints, totals, poll_s, now}`; `sparks_overview` reads only the sampler's cache.
- **clients.py**: who uses each model server. vLLM never records who asks but its uvicorn logs every request (`INFO:     <ip>:<port> - "POST /v1/chat/completions HTTP/1.1" 200 OK`), so `Clients` follows the endpoints `Serving` already follows (`Serving.infos()`, the same cached list) and a collector thread reads, per endpoint and never on a request, the lines written since a cursor with `remote/accesslog.py` on the head Spark: `docker logs --timestamps --since <cursor>` of the first container among the candidates `Recipes.log_containers` gives (the id in the health script's `memory_guard.container_id`, the recipe's `container`, the head's containers that publish the port or run `--port N`, the only engine container), `sudo -n docker` when the plain command is denied (never a password; the answer says which was used and the next read starts with it), only access lines newer than the cursor, at most 20000, plus `$SSH_CONNECTION`'s client address (the address of this PC as the Sparks see it; dropped behind a jump host). Every ~20 s while the Serving page or tools were used in the last 2 min, every 2 min otherwise; a read that fails (no container, docker denied, SSH down) is reported on the card and retried after a pause. The parser (`parse_line`) takes lines with or without docker's RFC 3339 stamp, bracketed or bare IPv6, IPv4-mapped addresses, and ignores anything else; `classify` gives the API kind (chat, completions, responses, messages, embeddings, other) or *poll* (`GET /health`, `/v1/models`, `/metrics`...). Per address it keeps minute buckets of counts per kind plus errors (non-2xx) for 24 h (the rolling hour sums the buckets that end inside it), first and last seen; loopback addresses are only counted (*local probes*). The cursor is the stamp of the newest line in nanoseconds (the lines stamped exactly at it are remembered, so an overlapping read never counts twice; a quiet log moves it to five seconds before the Spark's clock) and the Spark's clock skew is measured on every read. Names: the `client_names` setting `{address: name}` (`client_name_set` tool, edited in place on the card) wins; otherwise an address of this PC (the SSH client address, the address the system routes to the server, the local address of the connections below) is «Este PC» and an address of a Spark (from its probed interfaces and `api_host`) takes the Spark's name. This PC in detail: while someone looks (every 2 s) `local_processes` lists the ESTABLISHED TCP connections (`psutil.net_connections`) whose remote end is a server's resolved host and port and maps their pid to a program (`process_label`: `-m x_hoard` → «X's Hoard», Faustus and the assistants by their command line or folder, `node`/`python` by their script, the executable name otherwise); `AccessDenied` on the table or on a process is shown as such, never raised. `clients` travels in `GET /api/serving` and `serving_stats`; `data/clients.json` holds the 24 h buckets and cursors (saved at most every 60 s). Limits: one address is one device (programs on other computers are not told apart, a proxy hides its clients), the log only has what the container wrote since it started, and the local list is a snapshot of what is connected now.
- **speedcard.py**: the speed card and the capacity card of a model server. `benchmark` (asyncio + httpx, an injectable transport) sends streaming `chat/completions` with `stream_options.include_usage` at each concurrency level (1, 8, 16, 64 by default): unique prompts (a random nonce first), `max_tokens` fixed (256) and `ignore_eos` (dropped for the rest of the run when the first warm-up round is answered 400/422), one discarded warm-up round and `rounds` (3) measured ones per level. A request is the time to its first non-empty delta of any kind (content or reasoning) and its tokens (`usage.completion_tokens`, else the number of deltas: `tokens_source`); a round is its wall time, aggregate tokens per second (successful requests only), the median of per-stream `(tokens-1)/decode time` and TTFT p50/p95; a level is the median over its rounds (a round where everything failed is out of the medians and in the error count). `SpeedCards` runs it with `Jobs.start_local` (below), refuses a second run on the same endpoint (`busy`), saves finished cards (not cancelled ones) in `data/speedcards.json` (`{cards: {<base url>: [last 20]}}`) and builds the capacity card (`capacity_card`: `max_model_len` from `/v1/models`, `vllm:cache_config_info` → `num_gpu_blocks` × `block_size`, the recipe's `context_verified` / `measured`; cached 10 s; a source that fails leaves its fields empty and lists the error). Tools `speed_card` (read) and `speed_card_run` (`confirm`).
- **jobs.py, local jobs**: `Jobs.start_local(node, work, kind, title)` runs `work(LocalJob)` on a thread of this app and tracks it like any job (same record, `jobs_list`, `job_get`, `job_cancel`, events); `LocalJob.report(progress, line)` feeds the progress bar and the log, `cancelled` is set by `cancel`. They are never refreshed from a Spark and a restart of the app marks the ones still running as `lost`.
- **plans.py** / **plan_tools.py**: what happens later. A plan (`load` or `unload`) is a row of `plans.json`; `Services._housekeeping` calls `tick` every 5 s and each step only starts work in `recipes.py` and looks at its state, so a restart resumes it. A load on a Spark that is a workshop goes through `Workshop.close` and waits while the workshop is changing. A step that raises is retried every minute until `LATE_S`.
- **offline.py** / **sw.js**: gzip for text (never for streams, files or the router) and the service worker: shell and assets by build, last answer of the read-only routes and tools with `X-Prometheus-Kept`; writes are never kept.
- **family_materials.py** / **family_proposals.py**: what the rest of the family sees and exports, and an agent's changes to a recipe or an incident note kept apart (`hoard_link.fam_materials`, `fam_proposals`). The agent routes are built in `main.create_app` with the proposals of that data folder.
- **thermal.py**: the heat rule over the readings of the poller (no traffic of its own). Two readings in a row raise the level of a Spark; every reading of the last two minutes must be low to bring it down. `Services._housekeeping` keeps the levels and `Alerts.heat` the incidents (`kind: heat`, `level`, `peak_c`).
- **xidwatch.py**: the GPU error watcher. A thread wakes every second and, when `xid_watch` is on and `xid_interval_s` (60) has passed, runs `journalctl -k --since <cursor> --no-pager -o short-iso` on each enabled Spark (first scan `2 minutes ago`; the same command prints the Spark's `date`, which minus 5 s becomes the next cursor; a Spark that is off, unreachable or whose journal is unreadable is reported in `nodes` and keeps its cursor). `classify` keeps lines with `NVRM: Xid (PCI:...): <code>`, `NV_ERR_GPU_IN_FULLCHIP_RESET` / `FULLCHIP_RESET`, or `GSP` with error / timeout / fail; events `{id, node, t, stamp, line, kind, xid, pci, meaning, notified}` are deduplicated by (Spark, line) and bounded (500) in `data/xid_events.json` together with the cursors. New events of a Spark make one notification through `hoard_link.fam_notify` (hub facet `notify`, priority high, group `gpu-xid`; not in demo mode; `notified` says whether the hub took it). Nothing here changes a Spark. Read with the `xid_events` tool; `sparks_overview` carries `xid` (count in 24 h per Spark).
- **workshop/** (docs/WORKSHOP.md): a Spark as the model's or as a workshop. `core.py` measures the modes and runs opening and closing as one operation with steps; `tasks.py` is the queue of heavy jobs over `jobs.py`; `kinds.py` reads the kinds of `kinds/`; `ui/` is a mountable module of the page (served at `/workshop/ui.js`), while this app's own Workshop section is `client/src/pages/Taller.jsx` with `components/WorkshopTasks.jsx` and `workshop-dialogs.jsx`, and what is scheduled is `components/Scheduled.jsx` (first page, `#/?plan=<id>`); `remote/workshop.py` reads and stops what lives in the workshop folder; `remote/doorbell.py` answers on the model's port while it is unloaded.
- **house/** (docs/HOUSE.md): the Sparks with nobody around. `core.py` keeps one record per trouble, with its tries, and the notices; `checks.py` judges what `remote/house.py` reads on each Spark; `serving.py` asks the model and loads it again; `pc.py` asks the remote control of the PC, wakes it and leaves orders for its watch; `copies.py` and `night.py` make the nightly copy with `remote/keep.py`; `cool.py` and `lookout.py` are left on the Sparks and need nothing of this app to run.
- **relay/** (docs/RELAY.md): another Spark goes on with Faustus and Hermes when theirs goes off. `desk.py` puts the programs in place and says how it is; `post.py` (who is in charge), `flow.py` (the live copy), `trip.py` (the Hub and its apps while they are on a trip there), `carry.py` and `merge.py` run on the Sparks with the standard library alone, started by cron.
- **desktop.py / remote/desktop.py**: the remote desktop. `Desktop` (owned by `Services`) runs `remote/desktop.py` on a Spark (`status`, `start`, `stop`; Python on stdin, one JSON line back, like the other helpers). `start` writes `~/.config/prometheus-desktop/xstartup` (`setxkbmap <desktop_keymap>`, then `dbus-launch --exit-with-session startxfce4`), pins xfce4-terminal and Thunar as the helpers if the user has none, runs `vncserver <desktop_display> -localhost yes -SecurityTypes VncAuth -PasswordFile ... -geometry <desktop_geometry>` and, when `desktop_idle_min` > 0, a detached watchdog (`watchdog.py`: every 20 s it counts established connections to the VNC port with `ss` and runs `vncserver -kill` after the idle time, so it works without this app). `stop` kills the session and the watchdog, waits for the port to close, escalates to TERM/KILL if needed and removes stale `/tmp/.X<n>-lock`. The per-node password is 8 random alphanumerics (VNC authentication only uses 8), kept in `data/desktop-passwords.json` (0600 where the OS allows) and turned into the Spark's `passwd` file by `vncpasswd -f` fed on stdin (never on a command line). `install` is a detached job (`kind desktop_install`): `sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends <packages>` (retrying after `apt-get update`), refused without `confirm` and when `sudo -n` fails. The browser side: `GET /api/desktop/<node>/session` (the page only: gives the password; 503 while nothing runs) and `WS /api/desktop/<node>/ws` (`api/desktop.py`), which accepts the `binary` subprotocol and bridges frames to `127.0.0.1:<5900+n>` through `Transport.open_tunnel` (a paramiko `direct-tcpip` channel on the node's existing SSH connection: no ssh process, no port opened on the PC or the Spark), one reader thread per viewer. The Hoard Link guard (`install_guard`) already wraps WebSocket scopes: the `Host` must be local/allowed and an `Origin` must be this app's own page, otherwise the upgrade is closed before it is accepted (tested). The UI (`pages/Escritorio.jsx`, lazy-loaded) embeds noVNC (`@novnc/novnc`, bundled by vite with `build.target: esnext` for its top-level await; no CDN). `websockets` is a dependency (uvicorn needs it to serve WebSockets). In the demo and the tests, `FakeTransport.open_tunnel` returns a channel that greets with an RFB banner and echoes upper-cased bytes.
- **fake.py**: the invented cluster for the demo and the tests (also answers streaming completions, `vllm:cache_config_info` and `journalctl -k` from `world.kernel_log`).

The saved-speed comparison UI in `SpeedComparison.jsx` reads `speed_card` with `history:20`, through the existing API/tool handler. It selects two card IDs and one concurrency level, keeping the chosen IDs across refreshes while they remain in history. `speed-comparison.js` aligns by `n`; missing values stay null, zero readings stay zero, percentages are omitted for a zero denominator, and throughput/latency/error directions are interpreted separately. Each metric row repeats the concurrency; mobile rows show labeled baseline/selected/change fields. Model/settings/token-count differences remain inspectable. This UI starts no measurement and makes no causal claim about configuration changes. The existing Measure/Cancel/history/capacity actions remain. Its context provider reports the selected native card IDs, settings and concurrency for the assistant, without adding tools or write permissions.

Data folder (`data/`): `settings.json`, `state.json`, `jobs.json`, `macs.json`, `secrets.json` (Hugging Face token), `serving.json`, `clients.json`, `speedcards.json`, `xid_events.json`, `desktop-passwords.json`, `mcp-token`, `logs/`.

`serving.json` holds the cumulative tokens served per endpoint (prompt, generated, cached, requests), saved at most every 30 s and on exit with `write_json_atomic`: `offset` + `last` seen per counter, so a counter that drops (the container restarted) adds the last value seen to the offset and the totals keep growing; plus the `since` stamp and an overall total over every endpoint ever seen. Limits: counters live as long as the server's container, the totals only count what Prometheus' page showed while this app ran, and the in-memory samples (hence the charts) are lost on restart.

Recipe measurements pass unchanged through `recipes_list` (UI and MCP). `client/src/measurements.js` formats units and nested fields in Spanish and English; `RecipeMeasurements.jsx` presents a short summary and expandable full observations. This is presentation of recorded evidence, not a runtime context or accuracy certification.

`prometheus_link_health` is served by the local HTTP agent host. It does not consult Spark services, open SSH sessions or record agent activity.
