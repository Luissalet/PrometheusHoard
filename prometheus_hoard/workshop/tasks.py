"""The queue of heavy work: a mesh from a picture, a render, a slicing, a transcription... each on whatever Spark is a workshop and can.

A task waits until a Spark that is open as a workshop has what it needs free (the GPU goes to one task at a time; memory and cores are
counted), its files are carried there, the kind is installed the first time, and it runs as a detached job (``jobs.py``), so it survives
this app being closed. Its files stay in ``~/work/jobs/<id>/out`` of that Spark, readable from the page whatever the Spark does next.
Kept in ``<data>/workshop-tasks.json``; what is uploaded waits in ``<data>/workshop/in`` until it is carried."""

from __future__ import annotations

import base64
import json
import logging
import posixpath
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO, Optional
from urllib.parse import quote, unquote, urlsplit

from ..errors import SparkError
from ..hoard_link.atomic import read_json, write_json_atomic
from ..hoard_link.ids import new_id
from ..jobs import q
from .core import Workshop, progress_of, put, text
from .kinds import Kinds

log = logging.getLogger("prometheus.workshop.tasks")
FINAL = ("done", "failed", "cancelled")
KEEP = 300
HEAVY, SPARE_GB = 8, 6.0       # cores from which a job counts as heavy on the processor
UPLOAD_LIMIT = 40 * 2**30
RISK_WAIT_S = 60.0
NO_ROOM = re.compile(r"out of memory|OutOfMemory|MemoryAllocation|Cannot allocate memory", re.I)
ROOM_TRIES, ROOM_WAIT_S = 3, 90.0       # memory is shared with whatever else runs on the Spark: a task that did not fit waits and tries again
LATE_S = 600.0                  # a Spark whose last job ended longer ago than this is told to be left alone: whoever sends one after another pauses for seconds
UNREAD_S = 180.0                # how long the files of a finished job are asked for while its Spark answers everything else
SAFE = re.compile(r"[^\w.()\- ]+", re.UNICODE)


def safe_name(name: str) -> str:
    clean = SAFE.sub("_", posixpath.basename(str(name or "").replace("\\", "/"))).strip(" .")
    return clean[-120:] or "file"


def said_in(title: str, node_names: tuple[str, ...] = ()) -> dict[str, str]:
    """A title «project | piece | step» in its parts, without the name of the Spark, which is already told: ``{project, piece, step}``.
    With two parts they are the piece and the step; a title of any other shape is the piece."""
    parts = [p for p in (x.strip() for x in str(title or "").split(" | ")) if p]
    here = {n.lower() for n in node_names}
    parts = [p for i, p in enumerate(parts) if not i or p.lower() not in here]
    if len(parts) > 2:
        return {"project": parts[0], "piece": parts[1], "step": " | ".join(parts[2:])}
    return {"project": "", "piece": parts[0] if parts else "", "step": parts[1] if len(parts) > 1 else ""}


class Tasks:
    def __init__(self, workshop: Workshop, jobs: Any, files: Any, path: Path, spool: Path, *, kinds: Optional[Kinds] = None):
        self.workshop, self.jobs, self.files, self.path, self.spool = workshop, jobs, files, Path(path), Path(spool)
        self.cluster, self.clock = workshop.cluster, workshop.clock
        self.kinds = kinds or Kinds()
        self._lock = threading.RLock()
        raw = read_json(self.path, default={}) or {}
        self.tasks: dict[str, dict[str, Any]] = {t["id"]: t for t in raw.get("tasks", []) if isinstance(t, dict) and t.get("id")}
        self.installed: dict[str, list[str]] = raw.get("installed") if isinstance(raw.get("installed"), dict) else {}   # Spark -> "kind:version"
        self.last: dict[str, dict[str, Any]] = raw.get("last") if isinstance(raw.get("last"), dict) else {}      # Spark -> how its last job ended; it outlives the job
        for t in sorted((t for t in self.tasks.values() if t["state"] in FINAL and t.get("started") and t["node"]), key=lambda t: t["finished"] or 0):
            if (t["finished"] or 0) > (self.last.get(t["node"]) or {}).get("finished", 0):
                self._remember(t)
        for t in self.tasks.values():
            if t["state"] == "sending":                 # its files were on the way when the app closed
                t.update(state="queued", node="")
        workshop.tasks = self

    def _save(self) -> None:
        with self._lock:
            recent = sorted(self.tasks.values(), key=lambda t: -t["created"])
            self.tasks = {t["id"]: t for t in [t for t in recent if t["state"] not in FINAL] + [t for t in recent if t["state"] in FINAL][:KEEP]}
            write_json_atomic(self.path, {"tasks": list(self.tasks.values()), "installed": self.installed, "last": self.last})

    def _remember(self, task: dict[str, Any]) -> None:
        self.last[task["node"]] = {**{k: task.get(k) for k in ("id", "title", "state", "started", "finished", "error")}}

    # ------------------------------------------------------------------ files that come in
    def upload(self, name: str, stream: BinaryIO) -> dict[str, Any]:
        """Keep an uploaded file here until its task starts."""
        upload = new_id("up")
        folder = self.spool / upload
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / safe_name(name)
        size = 0
        with path.open("wb") as fh:
            while chunk := stream.read(2**20):
                size += len(chunk)
                if size > UPLOAD_LIMIT:
                    fh.close()
                    shutil.rmtree(folder, ignore_errors=True)
                    raise SparkError("too_large", "That file is over 40 GB.")
                fh.write(chunk)
        return {"upload": upload, "name": path.name, "size": size}

    def _uploaded(self, upload: str) -> Path:
        if not re.fullmatch(r"up_[0-9A-Za-z]+", str(upload or "")):
            raise SparkError("invalid", f"{upload!r} is not an uploaded file.")
        found = [p for p in (self.spool / upload).glob("*") if p.is_file()]
        if not found:
            raise SparkError("not_found", f"The uploaded file {upload} is no longer here.", hint="Upload it again.")
        return found[0]

    def _reference(self, raw: Any) -> dict[str, Any]:
        """An input as the caller gives it: ``{upload}``, ``{node, path}``, ``{url}``, ``{name, b64}`` or the text of one of them."""
        if isinstance(raw, str):
            value = raw.strip()
            if re.match(r"https?://", value):
                raw = {"url": value}
            elif value.startswith("up_"):
                raw = {"upload": value}
            else:
                node, sep, path = value.partition(":")
                if not sep:
                    raise SparkError("invalid", f"{value!r}: give a file as «spark2:/path», an address or an uploaded file.")
                raw = {"node": node, "path": path}
        if not isinstance(raw, dict):
            raise SparkError("invalid", "An input is an object or a text.")
        if raw.get("upload"):
            path = self._uploaded(raw["upload"])
            return {"upload": raw["upload"], "name": path.name, "size": path.stat().st_size}
        if raw.get("b64"):
            data = base64.b64decode(raw["b64"], validate=False)
            import io

            return {**self.upload(raw.get("name") or "file", io.BytesIO(data))}
        if raw.get("url"):
            url = str(raw["url"])
            if not re.match(r"https?://", url):
                raise SparkError("invalid", "url must be http or https.")
            return {"url": url, "name": safe_name(raw.get("name") or unquote(urlsplit(url).path) or "file")}
        if raw.get("node") and raw.get("path"):
            node = self.cluster.node(raw["node"])
            path = self.files.resolve(node, str(raw["path"]))
            return {"node": node.id, "path": path, "name": safe_name(raw.get("name") or path)}
        raise SparkError("invalid", "An input needs upload, node and path, url, or name and b64.")

    # ------------------------------------------------------------------ asking for work
    def create(self, kind_id: str, params: Optional[dict[str, Any]] = None, inputs: Optional[list[Any]] = None, *, node: str = "", title: str = "",
               by: str = "", wait_open: bool = True) -> dict[str, Any]:
        kind = self.kinds.get(kind_id)
        if kind.get("status") == "no":
            raise SparkError("unavailable", f"{kind['name']['en']}: not on these Sparks yet.", hint=(kind.get("why_not") or {}).get("en", ""))
        refs = [self._reference(i) for i in inputs or []]
        self.kinds.inputs(kind, [r["name"] for r in refs])
        clean = self.kinds.params(kind, params)
        names: list[str] = []
        for r in refs:                                   # two files with one name do not cover each other
            base, n = r["name"], 2
            while r["name"] in names:
                stem, dot, ext = base.rpartition(".")
                r["name"] = f"{stem or ext}-{n}{dot}{ext}" if dot else f"{base}-{n}"
                n += 1
            names.append(r["name"])
        want = self.cluster.node(node).id if node else ""
        if not wait_open and not self._open_nodes(want):
            raise SparkError("unavailable", "No Spark is open as a workshop.", hint="workshop_open turns one into a workshop.")
        label = title.strip()[:120] or (Path(names[0]).stem if names else str(clean.get("prompt") or clean.get("title") or "")[:60])
        task = {"id": new_id("wt"), "kind": kind["id"], "title": label or kind["name"]["es"], "params": clean, "inputs": refs, "want": want, "node": "", "by": by[:80],
                "state": "queued", "created": self.clock(), "started": None, "finished": None, "job": "", "progress": None, "step": None, "error": None, "outputs": [],
                "result": None, "waiting": None}
        with self._lock:
            self.tasks[task["id"]] = task
            self._save()
        self._tell("queued", task)
        self.tick()
        return self.view(task)

    def _tell(self, state: str, task: dict[str, Any]) -> None:
        """The canonical job events of the family: the Hub's Work page follows them."""
        if self.workshop.emit:
            self.workshop.emit(f"job.{state}", {"job_id": task["id"], "title": task["title"], "kind": self.kinds.get(task["kind"])["name"]["es"],
                                                "progress": task.get("progress"), "error": (task.get("error") or {}).get("es") or "", "gpu": bool(self._needs(task)["gpu"])})

    def get(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self.tasks.get(task_id)
        if not task:
            raise SparkError("not_found", f"No task {task_id}.")
        return task

    def _needs(self, task: dict[str, Any]) -> dict[str, Any]:
        """What the task takes of a Spark: what its kind says, or what the caller declared for its own worker."""
        needs = dict(self.kinds.get(task["kind"]).get("needs") or {})
        own = task["params"].get("needs") if isinstance(task["params"].get("needs"), dict) else {}
        needs.update({k: own[k] for k in ("gpu", "memory_gb", "cores") if k in own})
        return {"gpu": bool(needs.get("gpu")), "memory_gb": float(needs.get("memory_gb") or 2), "cores": int(needs.get("cores") or 4), "env": needs.get("env")}

    # ------------------------------------------------------------------ where it can run
    def _open_nodes(self, want: str = "") -> list[Any]:
        w = self.workshop
        op = w.operation
        moving = set(op["nodes"]) if op and op["state"] == "running" else set()
        return [n for n in self.cluster.enabled() if n.online and w.data["nodes"].get(n.id, {}).get("open") and n.id not in moving and (not want or n.id == want)]

    def _busy_with(self, node_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [t for t in self.tasks.values() if t["node"] == node_id and t["state"] in ("sending", "running")]

    def place(self, task: dict[str, Any], taken: Optional[set[str]] = None) -> tuple[Optional[Any], Optional[dict[str, str]]]:
        """The Spark this task goes to now, or why it waits."""
        if (task.get("not_before") or 0) > self.clock():
            if task.get("held"):
                return None, task["held"]
            when = time.strftime("%H:%M", time.localtime(task["not_before"]))
            return None, text(f"No cabía en la memoria: se intenta otra vez a las {when}", f"It did not fit in memory: next try at {when}")
        needs = self._needs(task)
        nodes = self._open_nodes(task["want"])
        if not nodes:
            op = self.workshop.operation
            if op and op["state"] == "running" and op["kind"] == "open" and (not task["want"] or task["want"] in op["nodes"]):
                return None, text(f"Preparando {', '.join(op['names'])}", f"Getting {', '.join(op['names'])} ready")
            if task["want"]:
                name = self.cluster.node(task["want"]).conf["name"]
                return None, text(f"Espera a que {name} esté en taller", f"Waiting for {name} to be a workshop")
            return None, text("Espera a que haya una Spark libre", "Waiting for a Spark to be free")
        reasons, fit = [], []
        for node in nodes:
            name = node.conf["name"]
            here = self._busy_with(node.id)
            gpu_task = next((t for t in here if self._needs(t)["gpu"]), None)
            free = ((node.metrics or {}).get("memory") or {}).get("available") or 0
            promised = sum(self._needs(t)["memory_gb"] for t in here if self.clock() - (t["started"] or self.clock()) < 90) * 1e9     # they have not taken it yet
            gpu = (node.metrics or {}).get("gpu") or {}
            heat, cores = gpu.get("temp_c") or 0, self.cluster.settings["workshop_cores"]
            guard = (self.workshop.seen.get(node.id) or {}).get("guard") or {}
            heavy = next((t for t in here if not self._needs(t)["gpu"] and self._needs(t)["cores"] >= HEAVY), None)
            if heat >= self.cluster.settings["workshop_cut_c"] - 6 or guard.get("up") and guard.get("level") == "cut":
                reasons.append(text(f"{name}: está a {heat:.0f} °C, espera a que se enfríe", f"{name}: it is at {heat:.0f} °C, waiting for it to cool"))
            elif needs["gpu"] and heavy:                      # the GPU or the cores at full, never both: that is what shuts these machines down
                reasons.append(text(f"{name}: los núcleos están con «{heavy['title']}»", f"{name}: its cores are on “{heavy['title']}”"))
            elif not needs["gpu"] and needs["cores"] >= HEAVY and (gpu_task or (gpu.get("util") or 0) >= 40):
                reasons.append(text(f"{name}: la GPU está trabajando y no se junta con otro trabajo pesado", f"{name}: its GPU is working and is not joined by another heavy job"))
            elif needs["gpu"] and gpu_task:
                reasons.append(text(f"{name}: la GPU está con «{gpu_task['title']}»", f"{name}: its GPU is on “{gpu_task['title']}”"))
            elif free - promised < (needs["memory_gb"] + SPARE_GB) * 1e9:
                reasons.append(text(f"{name}: faltan {(needs['memory_gb'] + SPARE_GB) - (free - promised) / 1e9:.0f} GB de memoria libre", f"{name}: {(needs['memory_gb'] + SPARE_GB) - (free - promised) / 1e9:.0f} GB of free memory short"))
            elif sum(self._needs(t)["cores"] for t in here) + needs["cores"] > cores and here:
                reasons.append(text(f"{name}: sin núcleos libres", f"{name}: no cores left"))
            else:
                others_gpu = sum(u.get("gpu_mb") or 0 for u in (self.workshop.seen.get(node.id) or {}).get("uses") or [] if u["kind"] != "task")
                ready = f"{task['kind']}:{self.kinds.get(task['kind'])['version']}" in self.installed.get(node.id, [])
                fit.append((not ready, needs["gpu"] and others_gpu > 2000, len(here), -free, node.id, node))
        if fit:
            return min(fit, key=lambda f: f[:5])[-1], None
        return None, {k: "; ".join(r[k] for r in reasons) for k in ("es", "en")}

    # ------------------------------------------------------------------ the clock
    def tick(self) -> None:
        with self._lock:
            running = [t for t in self.tasks.values() if t["state"] == "running"]
            queued = sorted((t for t in self.tasks.values() if t["state"] == "queued"), key=lambda t: t["created"])
        if running:
            self._follow(running)
        changed = False
        for task in queued:
            with self._lock:
                if task["state"] != "queued":
                    continue
                node, why = self.place(task)
                if node is None and not self._open_nodes(task["want"]) and self.workshop.lend(task["want"]):
                    node, why = self.place(task)
                if node is None:
                    changed = changed or task["waiting"] != why
                    task["waiting"] = why
                    continue
                task.update(state="sending", node=node.id, started=self.clock(), waiting=None, progress=None, step=text("Enviando los ficheros", "Sending the files"))
                changed = True
            threading.Thread(target=self._send, args=(task, node), name=f"workshop-task-{task['id'][-6:]}", daemon=True).start()
        if changed:
            self._save()

    def _folder(self, node: Any, task_id: str) -> str:
        return f"{self.workshop._expand(node, self.workshop.root)}/jobs/{task_id}"

    def _send(self, task: dict[str, Any], node: Any) -> None:
        """Carry the files, the kind and the order to the Spark and start it there."""
        try:
            risk = self.workshop.gpu_risk(node) if self._needs(task)["gpu"] else None
            if risk:                                     # it waits, and it is looked at again: nothing is sent to a GPU that would switch the machine off
                with self._lock:
                    if task["state"] == "sending":
                        task.update(state="queued", node="", started=None, step=None, waiting=risk, held=risk, not_before=self.clock() + RISK_WAIT_S)
                self._save()
                return
            task["held"] = None
            kind = self.kinds.get(task["kind"])
            base = self._folder(node, task["id"])
            tag = f"{kind['id']}-{kind['version']}"
            home = self.workshop._expand(node, self.workshop._remote(f"kinds/{tag}"))
            for name, data in self.kinds.files(kind).items():
                put(node, f"{home}/{name}", data)
            inputs = []
            total = len(task["inputs"])
            for i, ref in enumerate(task["inputs"]):
                if task["state"] == "cancelled":
                    return
                task["step"] = text(f"Enviando {ref['name']}", f"Sending {ref['name']}") if total == 1 else text(f"Enviando {i + 1} de {total}", f"Sending {i + 1} of {total}")
                dest = f"{base}/in/{ref['name']}"
                self._carry(ref, node, dest)
                inputs.append(dest)
            self._bring_kind(task, kind, node)
            root = self.workshop._expand(node, self.workshop.root)
            order = {"id": task["id"], "kind": kind["id"], "title": task["title"], "params": task["params"], "inputs": inputs, "out": f"{base}/out", "root": root,
                     "models": f"{root}/tools/models", "kind_dir": home}
            put(node, f"{base}/task.json", json.dumps(order, ensure_ascii=False, indent=1).encode("utf-8"))
            put(node, f"{base}/out/.keep", b"")
            with self._lock:
                if task["state"] == "cancelled":
                    return
                job = self.jobs.start(node.id, f"bash {q(home + '/run_task.sh')} {q(kind['id'])} {q(kind['version'])} {q(home)} {q(base)}", kind="workshop_task",
                                      title=task["title"], meta={"task": task["id"], "kind": kind["id"]}, env={"TALLER_ROOT": root, "TALLER_ENV": self._needs(task)["env"] or "",
                                                                                                            "TALLER_GPU_GB": str(round(self._needs(task)["memory_gb"])) if self._needs(task)["gpu"] else ""})
                task.update(state="running", job=job["id"], step=text("Empezando", "Starting"))
                self._save()
            self._tell("started", task)
        except Exception as exc:  # noqa: BLE001 - the task ends failed with the reason
            message = exc.message if isinstance(exc, SparkError) else f"{type(exc).__name__}: {exc}"
            log.warning("workshop task %s: %s", task["id"], message)
            self._finish(task, "failed", error=text(message, message))

    def _bring_kind(self, task: dict[str, Any], kind: dict[str, Any], node: Any) -> None:
        """Programs and weights that another Spark already has come from it: gigabytes that are not downloaded twice."""
        tag, env = f"{kind['id']}:{kind['version']}", self._needs(task)["env"]
        if tag in self.installed.get(node.id, []):
            return
        with_env = {f"{k['id']}:{k['version']}" for k in self.kinds.all() if (k.get("needs") or {}).get("env") == env} if env else set()
        plan = [([f"envs/{env}-{self.kinds.env_tag(kind)}", "python"], [n for n, tags in self.installed.items() if n != node.id and with_env & set(tags)]),
                ([f"kinds/{kind['id']}", *(kind.get("shares") or [])], [n for n, tags in self.installed.items() if n != node.id and tag in tags])]

        def tell(source: str, done: int, total: int) -> None:
            of = f" de {total / 1e9:.1f}" if total else ""
            task["step"] = text(f"Trayendo de {source} lo que ya tiene ({done / 1e9:.1f}{of} GB)", f"Bringing what {source} already has ({done / 1e9:.1f}{of.replace(' de', ' of')} GB)")

        for paths, sources in plan:
            if sources:
                self.workshop.borrow(node, paths, sources, tell)

    def _carry(self, ref: dict[str, Any], node: Any, dest: str) -> None:
        put(node, posixpath.dirname(dest) + "/.keep", b"")
        if ref.get("node") == node.id:
            res = node.transport.run(f"cp --reflink=auto {q(ref['path'])} {q(dest)}", timeout=1800)
            if res.rc != 0:
                raise SparkError("remote_failed", f"{ref['name']} could not be copied.", hint=res.err[-300:])
            return
        if ref.get("url"):
            import httpx

            with httpx.stream("GET", ref["url"], timeout=httpx.Timeout(600.0, connect=10.0), follow_redirects=True) as r:
                if r.status_code != 200:
                    raise SparkError("unavailable", f"{ref['name']}: HTTP {r.status_code}.")
                self._pour(r.iter_bytes(2**20), node, dest)
            return
        if ref.get("node"):
            _, _, stream = self.files.open_stream(ref["node"], ref["path"])
            self._pour(stream, node, dest)
            return
        with self._uploaded(ref["upload"]).open("rb") as fh:
            self._pour(iter(lambda: fh.read(2**20), b""), node, dest)

    @staticmethod
    def _pour(chunks: Any, node: Any, dest: str) -> None:
        with node.transport.sftp_lock:
            with node.transport.sftp().open(dest, "wb") as out:
                if hasattr(out, "set_pipelined"):
                    out.set_pipelined(True)
                for chunk in chunks:
                    out.write(chunk)

    def _follow(self, running: list[dict[str, Any]]) -> None:
        self.jobs.refresh([t["job"] for t in running])
        changed = False
        for task in running:
            try:
                job = self.jobs.get_raw(task["job"])
            except SparkError:
                self._finish(task, "failed", error=text("Se perdió su registro", "Its record was lost"))
                continue
            p = progress_of(job.get("log") or "")
            if p:
                if isinstance(p.get("progress"), (int, float)):
                    task["progress"] = max(0.0, min(0.99, float(p["progress"])))
                if p.get("es") or p.get("en"):
                    task["step"] = {"es": str(p.get("es") or p.get("en"))[:200], "en": str(p.get("en") or p.get("es"))[:200]}
                eta = p.get("eta_s")
                task["ready_at"] = self.clock() + float(eta) if isinstance(eta, (int, float)) else task.get("ready_at") if eta is None else None
                changed = True
                if p.get("installed"):
                    self._mark_installed(task)
            if job["state"] == "done":
                self._collect(task)
            elif job["state"] in ("failed", "lost", "cancelled"):
                tail = [ln for ln in (job.get("log") or "").splitlines() if ln.strip() and not ln.startswith("@@")]
                if job["state"] == "failed" and not task.get("asked_cancel") and any(NO_ROOM.search(ln) for ln in tail[-15:]):
                    task["tries"] = int(task.get("tries") or 0) + 1
                    if task["tries"] < ROOM_TRIES:
                        task.update(state="queued", node="", job="", progress=None, step=None, started=None, not_before=self.clock() + ROOM_WAIT_S * task["tries"])
                        changed = True
                        continue
                    self._finish(task, "failed", error=text("No ha cabido en la memoria: otra cosa la ocupa en esa Spark", "It did not fit in memory: something else is using it on that Spark"))
                    continue
                reason = next((ln for ln in reversed(tail) if re.match(r"\s*(ERROR|[A-Za-z.]*(Error|Exception))\b", ln)), tail[-1] if tail else job["state"])[-400:]
                self._finish(task, "cancelled" if task.get("asked_cancel") else "failed", error=None if task.get("asked_cancel") else text(reason, reason))
        if changed:
            self._save()

    def _mark_installed(self, task: dict[str, Any]) -> None:
        tag = f"{task['kind']}:{self.kinds.get(task['kind'])['version']}"
        row = self.installed.setdefault(task["node"], [])
        if tag not in row:
            row[:] = [t for t in row if not t.startswith(task["kind"] + ":")] + [tag]

    def _collect(self, task: dict[str, Any]) -> None:
        try:
            found = self.workshop.helper(task["node"], "outputs", task=task["id"])
        except SparkError as exc:
            log.info("outputs of %s: %s", task["id"], exc.message)
            since = task.setdefault("unread_since", self.clock())
            if self.cluster.node(task["node"]).online and self.clock() - since > UNREAD_S:      # it answers, and not this: a job that is over does not keep its cores
                self._finish(task, "failed", error=text(f"Terminó, pero no se pueden leer sus ficheros: {exc.message}", f"It ended, but its files cannot be read: {exc.message}"))
            return                                       # the Spark did not answer now: the next look asks again
        files = [f for f in found["files"] if not f["name"].endswith(".keep")]
        result = found.get("result") if isinstance(found.get("result"), dict) else {}
        if not files and not result.get("empty_ok"):
            self._finish(task, "failed", error=text("Terminó sin dejar ningún fichero", "It ended without leaving any file"))
            return
        self._mark_installed(task)
        task["outputs"], task["result"] = files, result
        self._finish(task, "done")

    def _finish(self, task: dict[str, Any], state: str, *, error: Optional[dict[str, str]] = None) -> None:
        with self._lock:
            if task["state"] in FINAL:
                return
            task.update(state=state, finished=self.clock(), error=error, ready_at=None, progress=1.0 if state == "done" else task.get("progress"))
            if state == "done":
                task["step"] = None
            if task["node"] and task["started"]:
                self._remember(task)
            for ref in task["inputs"]:
                if ref.get("upload") and state == "done" and not any(r.get("upload") == ref["upload"] for t in self.tasks.values() if t["state"] not in FINAL for r in t["inputs"]):
                    shutil.rmtree(self.spool / ref["upload"], ignore_errors=True)
            self._save()
        self._tell({"done": "done", "failed": "failed"}.get(state, "cancelled"), task)

    # ------------------------------------------------------------------ what a person does with them
    def cancel(self, task_id: str) -> dict[str, Any]:
        task = self.get(task_id)
        if task["state"] in FINAL:
            return self.view(task)
        task["asked_cancel"] = True
        job, before = task["job"], task["state"]
        self._finish(task, "cancelled")
        if before == "running" and job:
            try:
                self.jobs.cancel(job)
                self.workshop.helper(task["node"], "stop", names=[task["id"]], wait_s=5)
            except SparkError as exc:
                log.info("cancel %s: %s", task_id, exc.message)
        return self.view(task)

    def retry(self, task_id: str) -> dict[str, Any]:
        """The same task again, with the files it had on its Spark."""
        old = self.get(task_id)
        refs = []
        for ref in old["inputs"]:
            if ref.get("upload") and not (self.spool / ref["upload"]).is_dir():
                node = self.cluster.node(old["node"])
                refs.append({"node": node.id, "path": f"{self._folder(node, old['id'])}/in/{ref['name']}", "name": ref["name"]})
            else:
                refs.append(ref)
        return self.create(old["kind"], old["params"], refs, node=old["want"], title=old["title"], by=old["by"])

    def remove(self, task_id: str) -> dict[str, Any]:
        """Forget a finished task and delete its folder on the Spark."""
        task = self.get(task_id)
        if task["state"] not in FINAL:
            raise SparkError("busy", "That task is still going: cancel it first.")
        if task["node"]:
            node = self.cluster.node(task["node"])
            folder = self._folder(node, task["id"])
            if not re.fullmatch(r"/.+/jobs/wt_[0-9A-Za-z]+", folder):
                raise SparkError("invalid", f"{folder} is not the folder of a task.")
            res = node.transport.run(f"rm -rf {q(folder)}", timeout=120)
            if res.rc != 0:
                raise SparkError("remote_failed", f"Its folder could not be deleted: {res.err[-200:]}")
        with self._lock:
            self.tasks.pop(task_id, None)
            for ref in task["inputs"]:
                if ref.get("upload"):
                    shutil.rmtree(self.spool / ref["upload"], ignore_errors=True)
            self._save()
        return {"ok": True, "removed": task_id}

    def stop_all(self, node_ids: list[str], *, reason: str = "") -> None:
        for task in [t for t in self.tasks.values() if t["node"] in node_ids and t["state"] in ("running", "sending")]:
            self.cancel(task["id"])
            task["error"] = text("Se paró al volver al modelo", "Stopped when the model came back") if reason == "closing" else None
        self._save()

    # ------------------------------------------------------------------ views
    def view(self, task: dict[str, Any], *, log_lines: int = 0) -> dict[str, Any]:
        kind = self.kinds.get(task["kind"])
        name = self.cluster.node(task["node"]).conf["name"] if task["node"] else ""
        out = {k: task.get(k) for k in ("id", "kind", "title", "state", "created", "started", "finished", "progress", "step", "error", "waiting", "by", "params", "node", "want", "ready_at")}
        out.update(kind_name=kind["name"], node_name=name, gpu=self._needs(task)["gpu"], result=task.get("result") or {},
                   inputs=[{k: r.get(k) for k in ("name", "size", "node", "path", "url") if r.get(k)} for r in task["inputs"]],
                   seconds=round((task["finished"] or self.clock()) - task["started"], 1) if task["started"] else None, outputs=[])
        for f in task.get("outputs") or []:
            query = f"node={quote(task['node'])}&path={quote(f['path'])}"
            out["outputs"].append({**f, "url": f"/api/files/download?{query}", "view": f"/api/files/raw?{query}"})
        if log_lines and task.get("job"):
            try:
                out["log"] = self.jobs.view(self.jobs.get_raw(task["job"]), log_lines=log_lines)["log"]
            except SparkError:
                out["log"] = ""
        return out

    def list(self, *, state: str = "", kind: str = "", limit: int = 60) -> list[dict[str, Any]]:
        with self._lock:
            rows = sorted(self.tasks.values(), key=lambda t: -t["created"])
        if state == "active":
            rows = [t for t in rows if t["state"] not in FINAL]
        elif state:
            rows = [t for t in rows if t["state"] == state]
        return [self.view(t) for t in rows if not kind or t["kind"] == kind][:limit]

    def overview(self) -> dict[str, Any]:
        rows = self.list(limit=200)
        return {"active": [r for r in rows if r["state"] not in FINAL], "recent": [r for r in rows if r["state"] in FINAL][:12],
                "installed": {n: sorted(v) for n, v in self.installed.items()}}

    def about(self, node_id: str, title: str) -> dict[str, str]:
        return said_in(title, (node_id, self.cluster.node(node_id).conf["name"]))

    def rhythm(self, node_id: str, since: Optional[float] = None) -> dict[str, Any]:
        """Whether jobs keep coming to a Spark: ``{pieces, running, queued, last, waiting_s, late}``. ``pieces`` are the ones it is on (of the last job,
        when none runs) and ``waiting_s`` counts from the end of the last job
        (or from ``since``, when it was opened, if that was later) while none runs nor is asked for that Spark."""
        with self._lock:
            going = [t["title"] for t in sorted(self.tasks.values(), key=lambda t: t["started"] or 0) if t["node"] == node_id and t["state"] in ("sending", "running")]
            queued = sum(1 for t in self.tasks.values() if t["want"] == node_id and t["state"] == "queued")
            last = self.last.get(node_id)
        out: dict[str, Any] = {"pieces": list(dict.fromkeys(self.about(node_id, x)["piece"] for x in going or ([last["title"]] if last else []))),
                               "running": len(going), "queued": queued, "last": None, "waiting_s": None, "late": False}
        if last:
            out["last"] = {**last, **self.about(node_id, last["title"]), "seconds": round((last["finished"] or 0) - (last["started"] or 0), 1)}
        began = max((last or {}).get("finished") or 0, since or 0)
        if not going and not queued and began:
            out["waiting_s"] = round(max(0.0, self.clock() - began), 1)
            out["late"] = out["waiting_s"] >= LATE_S
        return out

    def running(self, node_id: str) -> list[dict[str, Any]]:
        return [{**self.view(t)} for t in self._busy_with(node_id)]

    def pending(self) -> bool:
        with self._lock:
            return any(t["state"] in ("running", "sending") or (t["state"] == "queued" and not t["want"]) for t in self.tasks.values())
