"""The workshop's tools: the same handlers serve MCP, the page and the Hub."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..errors import SparkError
from ..hoard_link.agentkit import Empty, Tool, ann


def _d(first: str, detail: str = "", synonyms: str = "") -> str:
    assert len(first) <= 110, first
    return "\n".join([first] + ([detail] if detail else []) + (["Sinónimos: " + synonyms] if synonyms else []))


NODES = Field(None, max_length=16, description="Sparks (id or name). Empty: all the enabled ones.")
RETURNS = ("When the model comes back by itself: {at: 'HH:MM' or seconds since 1970, idle: true (when the work is over; idle_min minutes of quiet, 10), "
           "demand: true (when somebody asks for the model), recipe?, grace_s?}. Any of the three, together if wanted.")


class PlanArgs(BaseModel):
    action: Literal["open", "close", "leave"] = Field(..., description="open: model to workshop. close: back to the model. leave: close the workshop of nodes and load nothing.")
    nodes: Optional[list[str]] = NODES
    recipe: str = Field("", max_length=64, description="close: the recipe to load. Empty: the one there was.")
    rest: str = Field("", max_length=64, description="open: another recipe to load on the Sparks that stay out of the workshop.")
    grace_s: Optional[float] = Field(None, ge=0, le=3600, description="close: seconds of warning before stopping what is running.")


class OpenArgs(BaseModel):
    nodes: Optional[list[str]] = NODES
    rest: str = Field("", max_length=64, description="Another recipe to load on the Sparks that stay out (plan.rest_choices lists what fits).")
    returns: Optional[dict[str, Any]] = Field(None, description=RETURNS)
    at: str = Field("", max_length=40, description="Do it later: 23:00 (the next one), +2h or an ISO date. It becomes a plan (plans_list, plan_change, plan_cancel). Empty: now.")
    expected: Optional[list[str]] = Field(None, description="Recipes the person agreed to unload; if that has changed nothing is done.")
    by: str = Field("", max_length=80)
    wait: bool = Field(False, description="Answer when it is ready instead of at once.")


class CloseArgs(BaseModel):
    load: bool = Field(True, description="false: close the workshop of nodes and load nothing; they stay free.")
    nodes: Optional[list[str]] = Field(None, description="With load=false, which Sparks. Empty: every one that is a workshop.")
    recipe: str = Field("", max_length=64, description="The recipe to load. Empty: the one there was, else the default chat recipe.")
    only: bool = Field(False, description="Load just that one. Otherwise the other models that were unloaded for the workshop come back too (plan.also).")
    grace_s: Optional[float] = Field(None, ge=0, le=3600, description="Seconds of warning before stopping what is running. Empty: 120 if something is.")
    by: str = Field("", max_length=80)
    wait: bool = Field(False, description="Answer when the model answers (or fails) instead of at once.")


class ReturnArgs(BaseModel):
    returns: Optional[dict[str, Any]] = Field(None, description=RETURNS + " Null: it stays a workshop until somebody closes it.")
    by: str = Field("", max_length=80)


class NeedArgs(BaseModel):
    who: str = Field(..., min_length=1, max_length=80)
    why: str = Field("", max_length=300)
    person: bool = Field(True, description="False for work nobody is waiting for: it is noted and never brings the model back.")


class HoldArgs(BaseModel):
    key: str = Field(..., min_length=1, max_length=120, description="The same key renews it. For an agent, the name of its copy.")
    node: str = Field(..., min_length=1, max_length=60)
    who: str = Field(..., min_length=1, max_length=80)
    what: str = Field("", max_length=300)
    until: Optional[float] = None
    ttl_s: float = Field(900, ge=60, le=86400, description="Let go by itself after this long without being renewed.")
    progress: Optional[float] = Field(None, ge=0, le=1)
    url: str = Field("", max_length=500)


class KeyArgs(BaseModel):
    key: str = Field(..., min_length=1, max_length=120)


class TasksArgs(BaseModel):
    state: Literal["", "active", "queued", "running", "done", "failed", "cancelled"] = ""
    kind: str = Field("", max_length=40)
    limit: int = Field(40, ge=1, le=300)


class TaskStartArgs(BaseModel):
    kind: str = Field(..., min_length=1, max_length=40, description="One of workshop_kinds: mesh, image, transcribe, video, render, slice...")
    inputs: list[Any] = Field(default_factory=list, max_length=60, description="Files: 'spark2:/path', an http address, {name, b64}, or what POST /api/workshop/files answered.")
    params: dict[str, Any] = Field(default_factory=dict, description="As workshop_kinds describes for that kind.")
    node: str = Field("", max_length=60, description="Only on this Spark. Empty: the best one open.")
    title: str = Field("", max_length=120, description="«project | piece | step» is shown in its parts, so the page says which piece each Spark is on.")
    by: str = Field("", max_length=80)


class TaskArgs(BaseModel):
    task: str = Field(..., min_length=1, max_length=80)
    lines: int = Field(40, ge=0, le=400)


def _open(s: Any, a: OpenArgs) -> Any:
    if a.at:
        return s.plans.open_workshop(a.nodes, a.at, rest=a.rest, returns=a.returns, by=a.by)
    op = s.workshop.open(a.nodes, rest=a.rest, returns=a.returns, by=a.by, expected=a.expected)
    return s.workshop.wait() if a.wait else op


def _close(s: Any, a: CloseArgs) -> Any:
    op = s.workshop.close(recipe=a.recipe, grace_s=a.grace_s, by=a.by, only=a.only) if a.load else s.workshop.leave(a.nodes, grace_s=a.grace_s, by=a.by)
    return s.workshop.wait() if a.wait else op


def _wait_task(s: Any, a: TaskArgs) -> Any:
    s.tasks.tick()
    return s.tasks.view(s.tasks.get(a.task), log_lines=a.lines)


R, W, D = ann(read_only=True), ann(), ann(destructive=True)
WORDS = "modo taller, sparks libres, descargar modelo, liberar sparks, trabajo pesado"

WORKSHOP_TOOLS: list[Tool] = [
    Tool("workshop_status", _d("What each Spark is for now: the model, or a workshop, and what runs on it. Modo taller: estado.",
                               "mode per Spark: model, loading, unloading, workshop, preparing, closing, free (no model and not opened) or offline, all measured. operation: the change "
                               "under way with its steps and left_s. returns: when the model comes back. demand: who asked for it meanwhile. tasks: the heavy work. work per Spark: the pieces it is on, its last job and how long it has waited for another (late: unattended).", WORDS),
         Empty, R, lambda s, a: s.workshop_status()),
    Tool("workshop_plan", _d("What opening or closing the workshop would do, without doing it. Qué pasaría al abrir o cerrar el taller.",
                             "open: who is using the model right now, what is unloaded and which Sparks are left without it. close: what would be stopped, and how long until the model answers.", WORDS),
         PlanArgs, R, lambda s, a: s.workshop.plan(a.action, a.nodes, recipe=a.recipe, rest=a.rest, grace_s=a.grace_s)),
    Tool("workshop_open", _d("Unload the model and turn Sparks into a workshop for agents and heavy work. Pasar a modo taller.",
                             "Look at workshop_plan first and tell the person who is using the model. Prepares each Spark (idempotent). Programs that ask for the model meanwhile are told when it "
                             "comes back.", WORDS), OpenArgs, W, _open, 3600.0),
    Tool("workshop_close", _d("Back to the model: warn, stop what is left, load the same recipe and check it answers. Volver al modelo.",
                              "Done only when the model has answered a question. Work kept in the copies stays on disk; only processes end. load=false with nodes closes only that workshop.", "cargar el modelo otra vez, cerrar el taller"),
         CloseArgs, W, _close, 3600.0),
    Tool("workshop_return", _d("Choose when the model comes back by itself: at a time, when idle or on demand. Que vuelva solo.", synonyms="vuelve sola, a las siete, al acabar"),
         ReturnArgs, W, lambda s, a: {"returns": s.workshop.set_returns(a.returns, a.by)}),
    Tool("workshop_cancel", _d("Stop the change under way (closing during its warning, loading, preparing). Cancelar el cambio.", synonyms="dejarlo como está"),
         Empty, W, lambda s, a: s.workshop.cancel()),
    Tool("workshop_need_model", _d("Say that somebody needs the model while it is unloaded. Necesito el modelo.",
                                   "If the workshop was opened with demand it comes back now; otherwise it is noted for the person. Answers when it is expected.", "hace falta el modelo"),
         NeedArgs, W, lambda s, a: s.workshop.need(a.who, a.why, person=a.person)),
    Tool("workshop_hold", _d("Say you are working on a Spark of the workshop, and how it goes. Renew it to keep it. Estoy usando esta Spark.",
                             "While somebody holds it the workshop does not count as idle, and closing it warns them.", "avisar de que trabajo aquí"),
         HoldArgs, W, lambda s, a: s.workshop.hold(a.key, node=a.node, who=a.who, what=a.what, until=a.until, ttl_s=a.ttl_s, progress=a.progress, url=a.url)),
    Tool("workshop_release", _d("Stop holding a Spark of the workshop. Ya no la uso.", synonyms="soltar"), KeyArgs, W, lambda s, a: {"ok": True, "released": s.workshop.let_go(a.key)}),
    Tool("workshop_kinds", _d("The heavy work a workshop can do: what each kind takes, needs and lasts. Tipos de trabajo pesado.",
                              "Each kind: inputs (files), params (with their choices), needs (GPU, memory), measured times on a Spark; status no says which ones do not run here yet and why.",
                              "malla 3D, imagen, transcribir, codificar vídeo, render de Blender, laminar, entrenar"),
         Empty, R, lambda s, a: {"kinds": s.tasks.kinds.list(), "installed": s.tasks.installed}),
    Tool("workshop_task_start", _d("Queue heavy work: 3D mesh, image, transcription, video, render, slicing. Encargar trabajo pesado.",
                                   "Waits by itself until a Spark is a workshop and has room. Follow it with workshop_task_get; its files come in outputs[].url.",
                                   "generar malla, renderizar, transcribir, laminar, codificar"),
         TaskStartArgs, W, lambda s, a: s.tasks.create(a.kind, a.params, a.inputs, node=a.node, title=a.title, by=a.by)),
    Tool("workshop_tasks", _d("Heavy work queued, running and done. Trabajos pesados.", synonyms="cola, progreso"),
         TasksArgs, R, lambda s, a: {"tasks": s.tasks.list(state=a.state, kind=a.kind, limit=a.limit)}),
    Tool("workshop_task_get", _d("One heavy task: progress, why it waits, its log and its files. Un trabajo pesado.", synonyms="cómo va, resultado"), TaskArgs, R, _wait_task),
    Tool("workshop_task_cancel", _d("Stop a heavy task. Cancelar un trabajo pesado."), TaskArgs, W, lambda s, a: s.tasks.cancel(a.task)),
    Tool("workshop_task_retry", _d("Run a heavy task again with the same files. Repetir un trabajo pesado."), TaskArgs, W, lambda s, a: s.tasks.retry(a.task)),
    Tool("workshop_task_remove", _d("Forget a finished task and delete its files from the Spark. Borrar un trabajo pesado y sus ficheros."), TaskArgs, D,
         lambda s, a: s.tasks.remove(a.task)),
]

__all__ = ["WORKSHOP_TOOLS", "SparkError"]
