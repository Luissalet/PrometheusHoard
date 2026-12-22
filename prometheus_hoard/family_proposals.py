"""An agent's changes to a recipe or to the note of an incident, kept apart until the person keeps or discards them one by one
(``hoard_link.fam_proposals``). Anything else asked as a proposal, such as loading a model, waits whole and runs when it is kept."""

from __future__ import annotations

import json
from typing import Any, Callable

from .errors import SparkError
from .hoard_link import fam_proposals
from .hoard_link.fam_proposals import MISSING

LABELS = {"title": "Nombre", "description": "Descripción", "notes": "Notas", "nodes": "Sparks", "head": "Spark principal", "port": "Puerto", "model": "Modelo", "engine": "Motor",
          "served_model_name": "Nombre servido", "max_model_len": "Contexto", "memory_gb": "Memoria por Spark", "tags": "Etiquetas", "env": "Variables", "note": "Nota", "reviewed": "Revisada"}


def _read(svc: Any, name: str) -> tuple[dict[str, Any], dict[str, str]]:
    folder = svc.recipes.folder / name
    raw = json.loads((folder / "recipe.json").read_text(encoding="utf-8"))
    return raw, {p.name: p.read_text(encoding="utf-8", errors="replace") for p in sorted(folder.glob("*.sh"))}


def _doc(raw: dict[str, Any], scripts: dict[str, str]) -> dict[str, Any]:
    # "scripts" of recipe.json names the files; here it is their text, one entry per file
    return {**{("script_names" if k == "scripts" else k): v for k, v in raw.items()}, "scripts": [{"id": k, "text": v} for k, v in sorted(scripts.items())]}


def load_recipe(svc: Any, name: str) -> Any:
    try:
        svc.recipes.load(name)
        return _doc(*_read(svc, name))
    except (SparkError, OSError, ValueError):
        return None


def apply_recipe(svc: Any, ref: fam_proposals.Ref, value: Any) -> None:
    raw, scripts = _read(svc, ref.id)
    parts = ref.parts
    if parts[0] == "scripts":
        text = value.get("text", "") if isinstance(value, dict) else value
        if value is MISSING:
            (svc.recipes.folder / ref.id / parts[1]).unlink(missing_ok=True)
            return
        if len(parts) > 2 and parts[2] != "text":
            return
        scripts = {parts[1]: text}
    else:
        key = "scripts" if parts[0] == "script_names" else parts[0]
        holder = raw
        for step in (key, *parts[1:])[:-1]:
            holder = holder.setdefault(step, {})
        last = (key, *parts[1:])[-1]
        if value is MISSING:
            holder.pop(last, None)
        else:
            holder[last] = value
    svc.recipes.write_recipe(ref.id, raw, {**_read(svc, ref.id)[1], **scripts}, overwrite=True)


def load_incident(svc: Any, ident: str) -> Any:
    try:
        review = svc.alerts.get(ident).get("review") or {}
    except SparkError:
        return None
    return {"note": review.get("note") or "", "reviewed": bool(review.get("reviewed"))}


def apply_incident(svc: Any, ref: fam_proposals.Ref, value: Any) -> None:
    now = {**load_incident(svc, ref.id), ref.parts[0]: value}
    svc.alerts.review(ref.id, reviewed=bool(now["reviewed"]), note=now["note"] or "")


def _changes(before: Any, after: Any) -> list[dict[str, Any]]:
    out = []
    for step in fam_proposals.diff(before, after):
        change = {"op": step["op"], "path": fam_proposals.join_path(step["parts"])}
        if step["after"] is not MISSING:
            change["after"] = step["after"]
        if step.get("position"):
            change["position"] = step["position"]
        out.append(change)
    return out


def _translate(svc: Any, name: str, args: dict[str, Any]) -> Any:
    if name == "recipe_write":
        recipe = str(args.get("recipe") or "")
        before = load_recipe(svc, recipe)
        if before is None:
            return None                    # a new recipe waits whole
        scripts = {**{s["id"]: s["text"] for s in before["scripts"]}, **(args.get("scripts") or {})}
        return {"uri": f"hoard://prometheus/recipe/{recipe}", "changes": _changes(before, _doc(args.get("definition") or {}, scripts))}
    if name == "incident_review":
        ident = str(args.get("incident_id") or "")
        before = load_incident(svc, ident)
        if before is not None:
            return {"uri": f"hoard://prometheus/incident/{ident}", "changes": _changes(before, {"note": args.get("note") or "", "reviewed": bool(args.get("reviewed"))})}
    return None


def _things(name: str, args: dict[str, Any], result: Any) -> list[str]:
    for key, kind in (("recipe", "recipe"), ("incident_id", "incident"), ("node", "node"), ("plan", "plan")):
        if isinstance(args.get(key), str) and args[key]:
            return [f"hoard://prometheus/{kind}/{args[key]}"]
    return []


def _label(doc: Any, path: str) -> str:
    parts = fam_proposals.split_path(path)
    if not parts:
        return ""
    return parts[1] if parts[0] == "scripts" and len(parts) > 1 else LABELS.get(parts[0], parts[0])


def build(data_dir: Any, ctx: Callable[[], Any], *, tools: Any, call: Callable[[Any, str, dict], Any]) -> fam_proposals.Proposals:
    proposals = fam_proposals.Proposals(data_dir, app="prometheus", ctx=ctx)
    proposals.kind("recipe", load=load_recipe, apply=apply_recipe, label=_label, title=lambda svc, i: svc.recipes.load(i)["title"],
                   url=lambda i, path: f"/#/modelos?s=recipes&recipe={i}")
    proposals.kind("incident", load=load_incident, apply=apply_incident, label=_label, title=lambda svc, i: svc.alerts.get(i)["name"],
                   url=lambda i, path: f"/#/?incident={i}&from=family")
    proposals.tools(tools, call=call, things=_things, propose=_translate)
    return proposals
