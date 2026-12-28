"""Process configuration (environment) and the editable settings (``<data>/settings.json``).

The cluster itself — which Sparks there are, how to reach them, where the models live and where the recipes are — is a setting, edited
from the UI or with ``cluster_set``; nothing about the machines is fixed in code. A first run with no settings proposes the three
``Spark1``..``Spark3`` SSH aliases that NVIDIA Sync writes, because that is what a fresh cluster has."""

from __future__ import annotations

import copy
import ipaddress
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import APP_ID, DEFAULT_PORT
from .hoard_link.appconfig import AppPaths, env_flag, env_int, env_str
from .hoard_link.atomic import read_json, write_json_atomic
from .hoard_link.guard import parse_allowed_hosts

REPO_ROOT = Path(__file__).resolve().parent.parent

NODE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def norm_ip(text: Any) -> str:
    """A client address in its canonical text form ("[::1]" -> "::1", IPv4-mapped IPv6 -> IPv4, zone dropped); "" when it is not an address."""
    raw = str(text or "").strip().strip("[]").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return ""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def default_recipes_dir() -> str:
    """``PROMETHEUS_RECIPES_DIR``, else ``Sparks cluster/recipes`` next to this repository (the shared folder the family keeps), else
    ``<repo>/recipes``."""
    env = env_str("PROMETHEUS_RECIPES_DIR")
    if env:
        return env
    sibling = REPO_ROOT.parent / "Sparks cluster" / "recipes"
    if sibling.parent.is_dir():
        return str(sibling)
    return str(REPO_ROOT / "recipes")


def default_nodes() -> list[dict[str, Any]]:
    return [
        {"id": f"spark{i}", "name": f"Spark{i}", "ssh": f"Spark{i}", "enabled": True, "api_host": "", "color": "", "host": "", "proxy_jump": ""}
        for i in (1, 2, 3)
    ]


DEFAULT_SETTINGS: dict[str, Any] = {
    "nodes": [],                     # filled with default_nodes() on first read
    "recipes_dir": "",               # filled with default_recipes_dir()
    "models_dirs": ["~/models"],     # where models live on every Spark (the first one receives downloads)
    "hf_cache": True,                # also list the Hugging Face cache (~/.cache/huggingface/hub)
    "poll_s": 2.0,                   # live metrics refresh while someone looks
    "idle_poll_s": 15.0,             # refresh when nobody looked for a minute
    "history_min": 30,               # minutes of metrics kept in memory for the charts
    "show_system": False,            # the explorer starts at the home folder; true shows "/" too (read-only outside home)
    "trash_dir": "~/.prometheus-trash",
    "remote_dir": "~/sparks",        # where recipes and job logs are copied on each Spark
    # Limits of a Spark while it is a workshop: what the GPU and every core at full ask at once is more than these machines give.
    "workshop_cores": 9,             # cores for everything the person's user runs there
    "workshop_cores_gpu": 4,         # the same while its GPU works: one or the other at full, never both
    "workshop_agents_max": 16,       # agents at once on one Spark
    "workshop_cut_c": 82.0,          # GPU temperature at which its GPU jobs are paused until it cools; a DGX Spark's GPU is rated up to 83
    "workshop_board_cut_c": 97.0,    # the same for the hottest sensor of the board, which shuts the machine down at 105
    "workshop_gpu_mhz": 2200,        # ceiling of the GPU clock, which stays afterwards (0 = as it is): without one its peaks of power switch these machines off
    "workshop_reserved": ["auto"],   # Sparks that are never a workshop; auto: the one where this app runs, with the services of the house
    "workshop_dir": "~/work",        # the folder of each Spark where agents and heavy work live while it is a workshop
    "ssh_timeout_s": 8.0,
    "default_endpoint": "",          # recipe whose endpoint is advertised first to Faustus and the family
    "client_names": {},              # {address: name} for the clients seen in the servers' access logs
    "xid_watch": True,               # read the kernel log of each Spark for NVIDIA Xid / full-chip reset / GSP errors (warns only)
    "xid_interval_s": 60.0,          # seconds between two reads of the kernel logs
    "xid_notify": True,              # tell the family hub (notifications) when a new error shows up
    "desktop_display": ":5",         # X display of the remote desktop session on every Spark (VNC port = 5900 + number, bound to 127.0.0.1)
    "desktop_geometry": "1600x900",  # size of that virtual screen
    "desktop_idle_min": 30,          # stop the session after this many minutes without a viewer (0 = never)
    "desktop_keymap": "es",          # keyboard layout set in the session (setxkbmap); empty = leave the default
    "history_days": 90,              # days of per-minute GPU / memory / temperature / power history kept in <data>/history.sqlite3
    "alert_watch": True,             # warn when a Spark stops answering or a model server stops serving
    "alert_after_s": 90.0,           # how long it must keep failing before it is an incident
    "alert_notify": True,            # also tell the family hub's notifications (the bus always gets the event)
    "thermal_resume_c": 82.0,        # GPU temperature at or under which a hot Spark may go back to full pace
    "thermal_slow_c": 88.0,          # from here: one piece of work at a time
    "thermal_pause_c": 92.0,         # from here: start nothing and tell a person
    "house_watch": True,             # look after the Sparks, the model and the family's services, and put right what fails (docs/HOUSE.md)
    "house_mode": "auto",            # away or home; auto: away without the Hub of the PC for two hours, or on a trip
    "house_lang": "es",              # language of what is sent to the phone: es, en
    "house_ask_min": 10,             # minutes between two questions to the model
    "house_brake": True,             # a small program in each Spark lowers its clocks before the heat turns it off (needs sudo without a password)
    "house_copy": True,              # copy every night the data of the apps that live on a Spark to another one, and prove it can be restored
    "house_copy_at": "04:30",
    "house_copy_to": "",             # the Spark that keeps the copies; empty = the one with most room
    "house_copy_keep": 7,            # nights kept
    "house_copy_skip": [],           # more names of files and folders to leave out
    "house_report": "away",          # the line of the day on the phone: away, always, never
    "house_report_at": "09:00",
    "house_gpu_cap": {},             # {spark: MHz}: the top GPU clock of that Spark, instead of workshop_gpu_mhz; it is put back after every restart
    "house_pc_url": "",              # the remote control of the PC on the private network (https://name:port): it is watched from here; empty = no PC
    "house_pc_name": "PC",           # what to call it in the notices
    "house_pc_wake_to": [],          # more addresses for its wake-on-LAN packet
    "energy_price_kwh": 0.0,         # price of a kWh to show what the Sparks cost in the history page; 0 = do not show
    "router_advertise": "auto",      # offer the request router (/router/v1) in the endpoint catalog: auto (models with 2+ replicas), always, never
    "router_extra": [],              # replicas that are not Spark recipes (a server on the PC): [{name, base_url, models, served}]
    "router_public_url": "",         # how other machines reach this app (http://host:5205); empty = the address of the default route
    "queue_enabled": True,           # the model queue: one address in front of the default chat model, with classes, for the whole family
    "queue_port": 8887,              # where it listens (on every address when the model runs on this machine, on 127.0.0.1 otherwise)
    "queue_host": "",                # the address to listen on; empty = as above
    "queue_public_url": "",          # how the others reach it; empty = the address of the model with that port
    "queue_limits": {},              # {person, sight, sight_busy, around, alone}: how many of each at once; empty = the measured ones
}
QUEUE_LIMITS = ("person", "sight", "sight_busy", "around", "alone")


@dataclass
class Config:
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "data")
    port: int = DEFAULT_PORT
    allowed_hosts: tuple[str, ...] = ()
    data_dir_configured: bool = False
    fake: bool = False              # demo/tests: an invented cluster in memory, no SSH
    background: bool = True         # the poller thread; tests switch it off

    @property
    def paths(self) -> AppPaths:
        return AppPaths(APP_ID, REPO_ROOT, self.data_dir, self.data_dir_configured)

    @property
    def token_path(self) -> Path:
        return self.paths.token_path

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def serving_path(self) -> Path:
        return self.data_dir / "serving.json"

    @property
    def clients_path(self) -> Path:
        return self.data_dir / "clients.json"

    @property
    def speedcards_path(self) -> Path:
        return self.data_dir / "speedcards.json"

    @property
    def xid_path(self) -> Path:
        return self.data_dir / "xid_events.json"

    @property
    def desktop_path(self) -> Path:
        return self.data_dir / "desktop-passwords.json"

    @property
    def history_path(self) -> Path:
        return self.data_dir / "history.sqlite3"

    @property
    def house_path(self) -> Path:
        return self.data_dir / "house.json"

    @property
    def modelq_path(self) -> Path:
        return self.data_dir / "modelq.sqlite3"

    @property
    def workshop_path(self) -> Path:
        return self.data_dir / "workshop.json"

    @property
    def tasks_path(self) -> Path:
        return self.data_dir / "workshop-tasks.json"

    @property
    def alerts_path(self) -> Path:
        return self.data_dir / "alerts.json"

    @classmethod
    def from_env(cls) -> "Config":
        data_env = env_str("PROMETHEUS_DATA_DIR")
        return cls(
            data_dir=Path(data_env).expanduser() if data_env else REPO_ROOT / "data",
            port=env_int("PROMETHEUS_PORT", default=DEFAULT_PORT) or DEFAULT_PORT,
            allowed_hosts=tuple(parse_allowed_hosts(os.environ.get("PROMETHEUS_ALLOWED_HOSTS", ""))),
            data_dir_configured=bool(data_env),
            fake=env_flag("PROMETHEUS_FAKE"),
        )


class Settings:
    """Thread-safe JSON settings with defaults; ``update`` validates and writes atomically."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        raw = read_json(self.path, default={}) or {}
        data = copy.deepcopy(DEFAULT_SETTINGS)
        if isinstance(raw, dict):
            data.update({k: v for k, v in raw.items() if k in DEFAULT_SETTINGS})
        if not data.get("nodes"):
            data["nodes"] = default_nodes()
        if not data.get("recipes_dir"):
            data["recipes_dir"] = default_recipes_dir()
        data["nodes"] = [normalize_node(n) for n in data["nodes"]]
        return data

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def __getitem__(self, key: str) -> Any:
        with self._lock:
            return copy.deepcopy(self._data[key])

    def update(self, changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = copy.deepcopy(self._data)
            changes = dict(changes)
            node_patch = changes.pop("nodes_patch", None)
            node_remove = changes.pop("nodes_remove", None)
            for key, value in changes.items():
                if key not in DEFAULT_SETTINGS:
                    raise ValueError(f"Unknown setting: {key}")
                if value is None:
                    continue
                data[key] = value
            if node_patch or node_remove:
                data["nodes"] = patch_nodes(data["nodes"], node_patch or {}, node_remove or [])
            data["nodes"] = [normalize_node(n) for n in data["nodes"]]
            ids = [n["id"] for n in data["nodes"]]
            if len(set(ids)) != len(ids):
                raise ValueError("Two Sparks share the same id")
            if not data["models_dirs"] or not all(isinstance(d, str) and d.strip() for d in data["models_dirs"]):
                raise ValueError("models_dirs needs at least one folder")
            data["poll_s"] = min(max(float(data["poll_s"]), 1.0), 30.0)
            data["idle_poll_s"] = min(max(float(data["idle_poll_s"]), 5.0), 300.0)
            data["history_min"] = int(min(max(int(data["history_min"]), 5), 240))
            data["ssh_timeout_s"] = min(max(float(data["ssh_timeout_s"]), 2.0), 60.0)
            data["client_names"] = normalize_client_names(data["client_names"])
            data["workshop_dir"] = normalize_workshop_dir(data["workshop_dir"])
            normalize_house(data, ids, changes)
            data["xid_watch"] = bool(data["xid_watch"])
            data["xid_notify"] = bool(data["xid_notify"])
            data["xid_interval_s"] = min(max(float(data["xid_interval_s"]), 15.0), 3600.0)
            data["desktop_display"] = normalize_display(data["desktop_display"])
            data["desktop_geometry"] = normalize_geometry(data["desktop_geometry"])
            data["desktop_idle_min"] = int(min(max(int(data["desktop_idle_min"]), 0), 1440))
            data["desktop_keymap"] = normalize_keymap(data["desktop_keymap"])
            data["history_days"] = int(min(max(int(data["history_days"]), 1), 730))
            data["alert_watch"] = bool(data["alert_watch"])
            data["alert_notify"] = bool(data["alert_notify"])
            data["alert_after_s"] = min(max(float(data["alert_after_s"]), 20.0), 3600.0)
            heat = [min(max(float(data[k]), 40.0), 110.0) for k in ("thermal_resume_c", "thermal_slow_c", "thermal_pause_c")]
            if not heat[0] < heat[1] < heat[2]:
                raise ValueError("The heat rule needs thermal_resume_c < thermal_slow_c < thermal_pause_c")
            data["thermal_resume_c"], data["thermal_slow_c"], data["thermal_pause_c"] = heat
            data["energy_price_kwh"] = round(min(max(float(data["energy_price_kwh"]), 0.0), 10.0), 4)
            if data["router_advertise"] not in ("auto", "always", "never"):
                raise ValueError("router_advertise must be auto, always or never")
            data["router_extra"] = normalize_router_extra(data["router_extra"])
            url = str(data["router_public_url"] or "").strip().rstrip("/")
            if url and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
                raise ValueError("router_public_url must look like http://host:5205")
            data["router_public_url"] = url
            data["queue_enabled"] = bool(data["queue_enabled"])
            data["queue_port"] = int(data["queue_port"])
            if not 1024 <= data["queue_port"] <= 65535:
                raise ValueError("queue_port must be between 1024 and 65535")
            data["queue_host"] = str(data["queue_host"] or "").strip()
            queue_url = str(data["queue_public_url"] or "").strip().rstrip("/")
            if queue_url and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", queue_url):
                raise ValueError("queue_public_url must look like http://host:8887/v1")
            data["queue_public_url"] = queue_url
            data["queue_limits"] = normalize_queue_limits(data["queue_limits"])
            self._data = data
            write_json_atomic(self.path, data)
            return copy.deepcopy(data)


def normalize_house(data: dict[str, Any], ids: list[str], changes: dict[str, Any]) -> None:
    if "house_copy_to" not in changes and data["house_copy_to"] not in ids:      # that Spark was removed
        data["house_copy_to"] = ""
    if "house_gpu_cap" not in changes:
        data["house_gpu_cap"] = {k: v for k, v in data["house_gpu_cap"].items() if k in ids}
    for key in ("house_watch", "house_brake", "house_copy"):
        data[key] = bool(data[key])
    for key, choices in (("house_mode", ("auto", "away", "home")), ("house_report", ("away", "always", "never")), ("house_lang", ("es", "en"))):
        if data[key] not in choices:
            raise ValueError(f"{key} must be one of: " + ", ".join(choices))
    for key in ("house_copy_at", "house_report_at"):
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(data[key])):
            raise ValueError(f"{key} must be a time such as 04:30")
    data["house_ask_min"] = int(min(max(int(data["house_ask_min"]), 2), 240))
    data["house_copy_keep"] = int(min(max(int(data["house_copy_keep"]), 1), 60))
    if data["house_copy_to"] and data["house_copy_to"] not in ids:
        raise ValueError(f"house_copy_to: unknown Spark {data['house_copy_to']!r}")
    if not isinstance(data["house_copy_skip"], list) or not all(isinstance(x, str) and x.strip() for x in data["house_copy_skip"]):
        raise ValueError("house_copy_skip must be a list of names")
    data["house_pc_url"] = str(data["house_pc_url"] or "").strip().rstrip("/")
    if data["house_pc_url"] and not data["house_pc_url"].startswith("https://"):
        raise ValueError("house_pc_url must start with https://")
    data["house_pc_name"] = str(data["house_pc_name"] or "").strip()[:40] or "PC"
    if not isinstance(data["house_pc_wake_to"], list):
        raise ValueError("house_pc_wake_to must be a list of addresses")
    data["house_pc_wake_to"] = [str(ipaddress.ip_address(str(x).strip())) for x in data["house_pc_wake_to"] if str(x).strip()]
    caps = data["house_gpu_cap"]
    if not isinstance(caps, dict) or any(k not in ids for k in caps):
        raise ValueError("house_gpu_cap must be {spark id: MHz}")
    data["house_gpu_cap"] = {k: int(min(max(int(v), 500), 4000)) for k, v in caps.items() if v}


def normalize_workshop_dir(value: Any) -> str:
    """A folder of its own inside the Spark user's home: closing the workshop stops whatever runs in it."""
    text = str(value or "").strip().rstrip("/")
    if not re.fullmatch(r"(~|/home/[^/\s]+)(/[A-Za-z0-9._-]+)+", text) or ".." in text.split("/"):
        raise ValueError("workshop_dir must be a folder inside the home of the Spark user, such as ~/work")
    return text


def normalize_display(value: Any) -> str:
    text = str(value or "").strip()
    if not re.fullmatch(r":\d{1,3}", text) or int(text[1:]) < 1:
        raise ValueError("desktop_display must look like :5 (a display number from 1 to 999)")
    return f":{int(text[1:])}"


def normalize_geometry(value: Any) -> str:
    m = re.fullmatch(r"(\d{3,5})x(\d{3,5})", str(value or "").strip().lower())
    if not m or not (320 <= int(m.group(1)) <= 7680 and 240 <= int(m.group(2)) <= 4320):
        raise ValueError("desktop_geometry must look like 1600x900")
    return f"{int(m.group(1))}x{int(m.group(2))}"


def normalize_keymap(value: Any) -> str:
    text = str(value or "").strip()
    if text and not re.fullmatch(r"[A-Za-z0-9_,()-]{1,20}", text):
        raise ValueError("desktop_keymap must be a keyboard layout name such as es or us")
    return text


NODE_FIELDS = ("id", "name", "ssh", "enabled", "api_host", "host", "proxy_jump", "color")


def patch_nodes(nodes: list[dict[str, Any]], patch: dict[str, Any], remove: list[str]) -> list[dict[str, Any]]:
    """Merge only the given fields into the Sparks they name, leaving every other Spark and field as it is.

    ``remove`` drops Sparks by id (an id that is already gone is ignored). ``patch`` maps an existing Spark id to the fields to change
    (``id`` renames it); an id that does not exist yet adds a Spark and then needs at least ``ssh``."""
    if not isinstance(patch, dict) or not isinstance(remove, list):
        raise ValueError("nodes_patch must be an object {id: fields} and nodes_remove a list of ids")
    gone = {str(i).strip().lower() for i in remove}
    out = [dict(n) for n in nodes if str(n.get("id")).lower() not in gone]
    for raw_id, fields in patch.items():
        node_id = str(raw_id).strip().lower()
        if not isinstance(fields, dict):
            raise ValueError(f"nodes_patch[{raw_id}] must be an object of fields")
        unknown = [k for k in fields if k not in NODE_FIELDS]
        if unknown:
            raise ValueError(f"Unknown Spark field: {unknown[0]}")
        current = next((n for n in out if n["id"] == node_id), None)
        if current is not None:
            current.update(fields)
        elif fields.get("ssh"):
            out.append({**fields, "id": fields.get("id") or node_id})
        else:
            raise ValueError(f"Unknown Spark: {node_id}")
    return out


def normalize_router_extra(raw: Any) -> list[dict[str, Any]]:
    """Extra replicas for the request router: a name, an OpenAI-compatible base URL, the model names it answers to and, optionally,
    the name to send it when it serves the model under another one."""
    if not isinstance(raw, list):
        raise ValueError("router_extra must be a list of {name, base_url, models}")
    out: list[dict[str, Any]] = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("router_extra items must be objects {name, base_url, models}")
        name = " ".join(str(item.get("name") or "").split())[:60]
        url = str(item.get("base_url") or "").strip().rstrip("/")
        models = item.get("models") or []
        if isinstance(models, str):
            models = [m.strip() for m in models.split(",")]
        models = [str(m).strip()[:200] for m in models if str(m).strip()]
        if not name or name.lower() in seen:
            raise ValueError("Every extra replica needs its own name")
        if not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
            raise ValueError(f"{name}: base_url must look like http://host:port/v1")
        if not models:
            raise ValueError(f"{name}: list the model names it serves")
        seen.add(name.lower())
        out.append({"name": name, "base_url": url, "models": models[:20], "served": str(item.get("served") or "").strip()[:200]})
    return out[:20]


def normalize_queue_limits(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        raise ValueError("queue_limits must be an object {person, sight, sight_busy, around, alone}")
    out: dict[str, int] = {}
    for key, value in raw.items():
        if key not in QUEUE_LIMITS:
            raise ValueError(f"Unknown queue limit: {key} (use {', '.join(QUEUE_LIMITS)})")
        if value in (None, ""):
            continue
        number = int(value)
        if not 1 <= number <= 256:
            raise ValueError(f"queue_limits.{key} must be between 1 and 256")
        out[key] = number
    return out


def normalize_client_names(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError("client_names must be an object {address: name}")
    out: dict[str, str] = {}
    for key, value in raw.items():
        ip = norm_ip(key)
        if not ip:
            raise ValueError(f"Not an IP address: {key!r}")
        name = " ".join(str(value or "").split())[:60]
        if name:
            out[ip] = name
    return out


def normalize_node(node: Any) -> dict[str, Any]:
    if not isinstance(node, dict):
        raise ValueError("A node must be an object")
    node_id = str(node.get("id") or "").strip().lower()
    if not NODE_ID.match(node_id):
        raise ValueError(f"Invalid node id: {node_id!r} (lowercase letters, digits, - and _)")
    ssh = str(node.get("ssh") or "").strip()
    if not ssh:
        raise ValueError(f"Node {node_id} needs an SSH alias or host")
    return {
        "id": node_id,
        "name": str(node.get("name") or node_id).strip()[:40],
        "ssh": ssh[:200],
        "enabled": bool(node.get("enabled", True)),
        "api_host": str(node.get("api_host") or "").strip()[:200],   # host other programs use for its HTTP servers; empty = its hostname
        "host": str(node.get("host") or "").strip()[:200],           # SSH address override (the alias keeps user and key); empty = the alias
        "proxy_jump": str(node.get("proxy_jump") or "").strip()[:200],  # reach it through another host (SSH alias), e.g. over a CX7 cable
        "color": str(node.get("color") or "").strip()[:20],
    }
