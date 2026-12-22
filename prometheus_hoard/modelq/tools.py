"""The model queue as tools for assistants and for the page."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ..errors import SparkError
from ..hoard_link.agentkit import Empty, Tool, ann

R = ann(True)
W = ann(False)


def _d(first: str, detail: str = "", synonyms: str = "") -> str:
    assert len(first) <= 110, first
    return "\n".join([first, *([detail] if detail else []), *(["Sinónimos: " + synonyms] if synonyms else [])])


class SpendArgs(BaseModel):
    days: int = Field(1, ge=1, le=366, description="1 = today.")
    app: str = Field("", max_length=60)


class PaceArgs(BaseModel):
    app: str = Field(..., min_length=1, max_length=60, description="App id as model_spend lists it.")
    task: str = Field("", max_length=60, description="One of its functions; empty = the whole app.")
    pace: Literal["normal", "slow", "night", "off"]


class TicketArgs(BaseModel):
    ticket: str = Field(..., min_length=3, max_length=80, description="The ticket model_queue shows.")


class ServedArgs(BaseModel):
    work: str = Field(..., min_length=1, max_length=200, description="The piece of work the calls said they were for.")
    kept: int = Field(0, ge=0)
    discarded: int = Field(0, ge=0)


def _do(services: Any, what: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        status, out = services.modelq.do(what, args)
    except RuntimeError as exc:
        raise SparkError("unavailable", f"The model queue is not running: {exc}") from exc
    if status >= 400:
        raise SparkError("not_found" if status == 404 else "invalid", str(out.get("error") or what))
    return out


MODELQ_TOOLS = [
    Tool("model_queue", _d("Who is using the language model now, who waits, their place and time, and if it is away. Cola del modelo.",
                           "One queue for the whole family. Classes from first to last: person, sight (on screen), due (with a time), back, night. "
                           "Background work is paused while a person is answered and goes on from the same word.",
                           "quién usa el modelo, por qué tarda, en qué puesto voy, peticiones en marcha"), Empty, R, lambda s, a: s.modelq.queue()),
    Tool("model_spend", _d("What each app and function spends of the model per day and what it was good for. Gasto del modelo.",
                           "seconds is machine time shared out among the answers written at once; kept and discarded are what became of the work.",
                           "quién gasta más, tokens por app, consumo, para qué ha servido"), SpendArgs, R, lambda s, a: s.modelq.spend(a.days, a.app)),
    Tool("model_pace", _d("How fast an app or one of its functions may use the model: normal, slow, only at night, off. Ritmo.",
                          "slow: one at a time and with rests; night: only at night with nobody around; off: it is told so at once.",
                          "bajar el ritmo, frenar una app, parar una función, solo de noche"), PaceArgs, W,
         lambda s, a: _do(s, "pace", {"app": a.app, "task": a.task, "pace": a.pace, "by": "agent"})),
    Tool("model_cancel", _d("Stop one request of the model by its ticket, also in the server. Cancelar una petición.", "", "parar respuesta, quitar de la cola"),
         TicketArgs, W, lambda s, a: _do(s, "cancel", {"ticket": a.ticket})),
    Tool("model_served", _d("Say what became of a piece of work: how much was kept and discarded. Apuntar para qué sirvió.", "Saying it again replaces it.",
                            "conservado, descartado, aprovechado"), ServedArgs, W, lambda s, a: _do(s, "served", {"work": a.work, "kept": a.kept, "discarded": a.discarded})),
]
