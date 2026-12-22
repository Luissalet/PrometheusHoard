"""The kinds of heavy work a workshop can do, one folder each under ``kinds/``: ``kind.json`` (what it takes, what it needs, what it
measured on a Spark), ``run.py`` and, when it needs programs or weights, ``install.sh``.

A kind is only files: adding one needs no code here. ``run.py task.json`` reads ``{params, inputs, out, root}``, prints ``@@{"progress":
0.4, "es": "...", "en": "..."}`` lines as it goes, leaves its files in ``out`` and a ``result.json`` with a summary. See docs/WORKSHOP.md."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from ..errors import SparkError

FOLDER = Path(__file__).resolve().parent / "kinds"


class Kinds:
    def __init__(self, folder: Path = FOLDER):
        self.folder = Path(folder)
        self._all: dict[str, dict[str, Any]] = {}
        for path in sorted(self.folder.glob("*/kind.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            data["id"] = path.parent.name
            data["folder"] = path.parent
            data["version"] = self._version(path.parent, data)
            self._all[data["id"]] = data

    def _version(self, folder: Path, data: dict[str, Any]) -> str:
        """Changes when what is installed for it changes: a Spark with another version installs again."""
        h = hashlib.sha256()
        for path in [folder / "install.sh", *sorted(folder.glob("*.txt")), self.env_file(data)]:
            if path and path.is_file():
                h.update(path.read_bytes())
        return h.hexdigest()[:10]

    def env_file(self, data: dict[str, Any]) -> Optional[Path]:
        env = (data.get("needs") or {}).get("env")
        return self.folder / "_envs" / f"{env}.txt" if env else None

    def env_tag(self, kind: dict[str, Any]) -> str:
        """The name of its Python environment on a Spark ends with this (``run_task.sh`` works it out the same way)."""
        env = self.env_file(kind)
        return hashlib.sha256(env.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:10] if env and env.is_file() else ""

    def files(self, kind: dict[str, Any]) -> dict[str, bytes]:
        """What travels to the Spark for a kind: its own files, the shared ones and its environment."""
        out = {p.name: p.read_bytes().replace(b"\r\n", b"\n") for p in sorted(kind["folder"].iterdir()) if p.is_file() and p.name != "kind.json"}
        shared = self.folder / "_shared"
        if shared.is_dir():
            out.update({p.name: p.read_bytes().replace(b"\r\n", b"\n") for p in sorted(shared.iterdir()) if p.is_file()})
        env = self.env_file(kind)
        if env and env.is_file():
            out["env.txt"] = env.read_bytes().replace(b"\r\n", b"\n")
        return out

    def get(self, kind_id: str) -> dict[str, Any]:
        kind = self._all.get(str(kind_id or "").strip().lower())
        if not kind:
            raise SparkError("not_found", f"There is no heavy work called {kind_id!r}.", hint="Known: " + ", ".join(self._all))
        return kind

    def all(self) -> list[dict[str, Any]]:
        return list(self._all.values())

    def list(self) -> list[dict[str, Any]]:
        rows = [{k: v for k, v in kind.items() if k != "folder"} for kind in self._all.values() if not kind.get("hidden")]
        return sorted(rows, key=lambda k: (k.get("status") == "no", k.get("order", 50), k["id"]))

    def params(self, kind: dict[str, Any], given: Optional[dict[str, Any]]) -> dict[str, Any]:
        """The parameters with their defaults, each one checked against what the kind says of it."""
        given = dict(given or {})
        out: dict[str, Any] = {}
        for p in kind.get("params") or []:
            name, value = p["id"], given.pop(p["id"], None)
            if value is None or value == "":
                if p.get("required"):
                    raise SparkError("invalid", f"{kind['id']}: {name} is missing.", hint=p["name"]["en"])
                out[name] = p.get("default")
                continue
            if p["type"] in ("int", "number"):
                try:
                    value = int(value) if p["type"] == "int" else float(value)
                except (TypeError, ValueError):
                    raise SparkError("invalid", f"{kind['id']}: {name} must be a number.") from None
                if (p.get("min") is not None and value < p["min"]) or (p.get("max") is not None and value > p["max"]):
                    raise SparkError("invalid", f"{kind['id']}: {name} goes from {p.get('min')} to {p.get('max')}.")
            elif p["type"] == "bool":
                value = value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "sí", "si", "on")
            elif p["type"] == "choice":
                options = [c["value"] for c in p["choices"]]
                match = next((o for o in options if str(o) == str(value)), None)
                if match is None:
                    raise SparkError("invalid", f"{kind['id']}: {name} is one of {', '.join(map(str, options))}.")
                value = match
            elif p["type"] == "json":
                if not isinstance(value, (dict, list)):
                    raise SparkError("invalid", f"{kind['id']}: {name} must be an object or a list.")
            else:
                value = str(value)
                if len(value) > int(p.get("max_length") or 20000):
                    raise SparkError("invalid", f"{kind['id']}: {name} is too long.")
            out[name] = value
        if given:
            raise SparkError("invalid", f"{kind['id']} does not know {', '.join(sorted(given))}.", hint="Its parameters: " + ", ".join(p["id"] for p in kind.get("params") or []))
        return out

    def inputs(self, kind: dict[str, Any], names: list[str]) -> None:
        spec = kind.get("inputs") or {"min": 0, "max": 0}
        if not spec.get("min", 0) <= len(names) <= spec.get("max", 1):
            raise SparkError("invalid", f"{kind['id']} takes {spec.get('min', 0)} to {spec.get('max', 1)} files.")
        accept = spec.get("accept")
        for name in names:
            if accept and not any(name.lower().split("?")[0].endswith(ext) for ext in accept):
                raise SparkError("invalid", f"{name}: {kind['id']} takes {' '.join(accept)}.")
