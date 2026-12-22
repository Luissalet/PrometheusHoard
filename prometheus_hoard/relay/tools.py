"""The relay's tools: the same handlers serve MCP, the page and the Hub."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..errors import SparkError
from ..hoard_link.agentkit import Empty, Tool, ann


def _d(first: str, detail: str = "", synonyms: str = "") -> str:
    assert len(first) <= 110, first
    return "\n".join([first] + ([detail] if detail else []) + (["Sinónimos: " + synonyms] if synonyms else []))


class MoveArgs(BaseModel):
    to: str = Field("", max_length=60, description="Spark that goes on; empty for the first in line.")
    confirm: bool = Field(False, description="Required: Faustus and Hermes stop for a minute and start on the other Spark.")


class NodeArgs(BaseModel):
    node: str = Field("", max_length=60, description="Spark with a copy; empty for the first in line.")


class RemoveArgs(BaseModel):
    forget: bool = Field(False, description="Delete the copies too.")


def _move(s: Any, a: MoveArgs) -> Any:
    if not a.confirm:
        raise SparkError("confirm_required", "Faustus and Hermes stop for about a minute and go on in the other Spark; nothing is lost.", hint="Repeat with confirm=true if the user asked for it.")
    return s.relay.move(a.to)


R, W = ann(read_only=True), ann()

RELAY_TOOLS: list[Tool] = [
    Tool("relay_status", _d("Who runs Faustus and Hermes, and what another Spark has to go on with. ¿Quién sigue si se apaga la Spark3?",
                            "sentence says it in one line; who: the apps it covers (the Hub too while it is on a trip there). sparks[].behind_s: how old the copy there is; tried: the last rehearsal. term: who is in charge, since when and why.", "relevo, conmutación, alta disponibilidad"),
         Empty, R, lambda s, a: s.relay.status()),
    Tool("relay_install", _d("Get two other Sparks ready to go on with Faustus and Hermes if theirs goes off. Preparar el relevo.",
                             "Leaves small programs on every Spark, started by cron, and a check before each service starts. The live copy begins by itself (minutes the first time). Asking again refreshes it.", "activar el relevo"),
         Empty, W, lambda s, a: s.relay.install(), 300.0),
    Tool("relay_rehearse", _d("Start the apps on another Spark with the copy of this moment, cut off from everything. Ensayar el relevo.",
                              "No mail, no message, no other app can be reached from there; it is deleted afterwards. Two or three minutes.", "probar el relevo"), NodeArgs, W, lambda s, a: s.relay.rehearse(a.node), 900.0),
    Tool("relay_address", _d("Give the Sparks in line an address of their own for the phone. Dirección propia para el móvil.",
                             "Fetches the private network's program on each (no privileges) and answers a link per Spark in open: the person opens it once and accepts. Without this nobody can open Faustus from outside while "
                             "its Spark is off.", "tailscale, abrir desde fuera"), Empty, W, lambda s, a: s.relay.address(), 600.0),
    Tool("relay_move", _d("Take Faustus and Hermes to another Spark on purpose, without losing anything. Pasar a otra Spark.", "relay_status follows it; relay_back brings them back.", "cambiar de Spark"),
         MoveArgs, W, _move),
    Tool("relay_back", _d("Bring Faustus and Hermes back to their Spark with what was written meanwhile. Volver a su Spark.",
                          "What comes back is compared on both ends before anything changes place; if they do not answer at home, the other Spark goes on.", "traer de vuelta"), Empty, W, lambda s, a: s.relay.back()),
    Tool("relay_uninstall", _d("Take the relay out of every Spark. Quitar el relevo."), RemoveArgs, W, lambda s, a: s.relay.uninstall(forget=a.forget), 300.0),
]
