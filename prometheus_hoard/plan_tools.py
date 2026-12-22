"""Tools for what is scheduled: models that load or unload, and workshops that open, at a time."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .hoard_link.agentkit import Tool, ann

WHEN = "07:00 (the next one), +2h, an ISO date (local time) or seconds since 1970."


class PlansArgs(BaseModel):
    ended: bool = Field(False, description="Also the plans that finished or were cancelled.")


class DeployAtArgs(BaseModel):
    recipe: str = Field(..., min_length=1, max_length=64)
    at: str = Field(..., min_length=1, max_length=40, description=WHEN)
    action: Literal["load", "unload"] = "load"
    stop_conflicts: bool = Field(False, description="Unload whatever uses those Sparks at that time.")
    reason: str = Field("", max_length=200)
    by: str = Field("", max_length=60, description="Who asks: an app or an agent.")


class PlanArgs(BaseModel):
    plan: str = Field(..., min_length=1, max_length=40, description="Plan id from plans_list.")


class PlanChangeArgs(PlanArgs):
    at: str = Field(..., min_length=1, max_length=40, description="New time: " + WHEN)


PLAN_TOOLS = [
    Tool("plans_list", "What will happen at a time: models that load or unload, Sparks that turn into a workshop (kind open). Lo programado.\n"
         "state: scheduled, loading, unloading, opening, done, failed, cancelled. error says why a step is waiting; it is tried again each minute.\n"
         "Sinónimos: programación, a qué hora se carga, temporizador", PlansArgs, ann(read_only=True), lambda s, a: {"plans": s.plans.list(ended=a.ended)}),
    Tool("deploy_at", "Load or unload a model at a time, also with this app restarted meanwhile. Programar un modelo.\n"
         "Asking again for the same recipe and action moves the plan. To free the Sparks for other work and have the model come back, use workshop_open.\n"
         "Sinónimos: cargar a las 7, programar carga, descargar por la noche, temporizador", DeployAtArgs, ann(),
         lambda s, a: s.plans.add(a.recipe, a.action, a.at, stop_conflicts=a.stop_conflicts, reason=a.reason, by=a.by)),
    Tool("plan_change", "Move the time of a plan. Cambiar la hora de lo programado.", PlanChangeArgs, ann(), lambda s, a: s.plans.change(a.plan, at=a.at)),
    Tool("plan_cancel", "Cancel a plan that has not begun, or clear one that failed. Cancelar lo programado.", PlanArgs, ann(), lambda s, a: s.plans.cancel(a.plan)),
    Tool("plan_retry", "Try a failed plan again now. Reintentar lo programado.", PlanArgs, ann(), lambda s, a: s.plans.retry(a.plan)),
]
