"""The house's tools: the same handlers serve MCP, the page and the Hub."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..errors import SparkError
from ..hoard_link.agentkit import Empty, Tool, ann


def _d(first: str, detail: str = "", synonyms: str = "") -> str:
    assert len(first) <= 110, first
    return "\n".join([first] + ([detail] if detail else []) + (["Sinónimos: " + synonyms] if synonyms else []))


class ActArgs(BaseModel):
    notice: str = Field(..., min_length=1, max_length=40, description="Id of a notice of house_status.")
    action: str = Field(..., min_length=1, max_length=40, description="Id of one of its actions, or done to set it aside.")


class HoldArgs(BaseModel):
    minutes: float = Field(..., ge=0, le=1440, description="How long to leave everything alone; 0 ends it.")
    why: str = Field("", max_length=200)


class CopyArgs(BaseModel):
    app: str = Field("", max_length=80, description="Only this app; empty for all of them.")
    whole: bool = Field(False, description="Read back every piece, not only what is new.")


class RestoreArgs(BaseModel):
    app: str = Field(..., min_length=1, max_length=80)
    stamp: str = Field("", max_length=40, description="Which copy (house_copies); empty for the newest.")
    only: Optional[list[str]] = Field(None, max_length=50, description="Only these files or folders, such as data/app.db. Empty: all its data.")
    confirm: bool = Field(False, description="Required: the app stops, its data are replaced by the copy's and what there was is set aside.")


class BootArgs(BaseModel):
    app: str = Field(..., min_length=1, max_length=80)
    stamp: str = Field("", max_length=40)


class InstallArgs(BaseModel):
    nodes: Optional[list[str]] = Field(None, max_length=16, description="Only on these Sparks; empty for all that answer.")


class SeenArgs(BaseModel):
    key: str = Field(..., min_length=1, max_length=40)


class PcArgs(BaseModel):
    url: Optional[str] = Field(None, max_length=200, description="The address of the remote control of the PC on the private network, https://name:port. Empty stops watching it. Without it, it is only read.")
    name: Optional[str] = Field(None, max_length=40, description="What to call it in the notices (PC).")
    wake_to: Optional[list[str]] = Field(None, max_length=8, description="More addresses to send the wake-on-LAN packet to, when the Sparks and the PC are on different networks.")


class PcOrderArgs(BaseModel):
    what: Literal["wake", "hand", "page", "tailscale", "restart"] = Field(..., description="wake: switch it on. hand, page, tailscale: start again that part of its remote control. restart: restart Windows.")
    confirm: bool = Field(False, description="Required for restart: whatever is not saved on that PC is lost.")


class ReloadArgs(BaseModel):
    recipe: str = Field("", max_length=64, description="Empty: the one that has to be answering.")


def _restore(s: Any, a: RestoreArgs) -> Any:
    if not a.confirm:
        raise SparkError("confirm_required", f"{a.app} stops for a minute and its data go back to the copy; what there is now is set aside, not deleted.", hint="Repeat with confirm=true if the user asked for it.")
    return s.house.restore(a.app, a.stamp, a.only)


def _pc(s: Any, a: PcArgs) -> Any:
    changes = {f"house_pc_{k}": v for k, v in a.model_dump(exclude_none=True).items()}
    if changes:
        s.settings.update(changes)
        s.house._wake.set()
    return {"pc": s.house.pc_view()}


def _pc_order(s: Any, a: PcOrderArgs) -> Any:
    if a.what == "restart" and not a.confirm:
        raise SparkError("confirm_required", "Windows closes on that PC and starts again: what is not saved is lost.", hint="Repeat with confirm=true if the user asked for it.")
    return s.house.pc_order(a.what)


def _boot(s: Any, a: BootArgs) -> Any:
    h = s.house
    stamp = a.stamp or next((c["stamp"] for c in h.copy_list(True)["copies"] if c["app"] == a.app), "")
    if not stamp:
        raise SparkError("not_found", f"There is no copy of {a.app}.")
    return {"app": a.app, "stamp": stamp, **h.copies.boot(a.app, stamp, used=h.data["copy"].get("keeper") or "")}


R, W, D = ann(read_only=True), ann(), ann(destructive=True)
WORDS = "vigilancia, casa sola, de vacaciones, todo bien, qué ha pasado"

HOUSE_TOOLS: list[Tool] = [
    Tool("house_status", _d("How the Sparks, the model and the services are, what happened and what waits for a person. ¿Va todo bien?",
                            "notices: only what needs a person, each with its actions (house_act). log: what failed and was put right. model.asked: the last real question. sparks[].brake: how far it is slowed down "
                            "by heat. copy: last night's copy with its proof. report.today: all of it in one line.", WORDS), Empty, R, lambda s, a: s.house.status()),
    Tool("house_act", _d("Press the button of a notice: restart, load again, go back to the copy... Hacer lo que pide un aviso.", "Runs in the background; house_status shows doing.", "arreglar, reiniciar, volver a cargar"),
         ActArgs, W, lambda s, a: s.house.act(a.notice, a.action)),
    Tool("house_ready", _d("What has to be true before leaving the Sparks alone, measured now. ¿Puedo irme?", "Each row: ok (null: unknown or on its way), text, and fix with what to do about it.",
                           "antes de irme, lista de vacaciones, apagar el PC"), Empty, R, lambda s, a: s.house.ready()),
    Tool("house_hold", _d("Leave everything alone while somebody works on the Sparks. No toques nada un rato.", "Nothing is repaired nor told until then. Use it before an update or before stopping a service by hand.",
                          "mantenimiento, pausa, estoy trabajando"), HoldArgs, W, lambda s, a: s.house.hold(a.minutes, a.why)),
    Tool("house_copy_now", _d("Copy the data of the apps to another Spark now, and prove it can be restored. Hacer la copia ahora.", "A job: follow it with job_get. Only what changed travels.", "copia de seguridad, backup"),
         CopyArgs, W, lambda s, a: s.house.copy_now(app=a.app, whole=a.whole)),
    Tool("house_copies", _d("The copies there are of each app, with their proof. Copias guardadas.", synonyms="backups, noches"), Empty, R, lambda s, a: s.house.copy_list(True), 300.0),
    Tool("house_restore", _d("Put the data of an app back to a copy; what there was is set aside. Volver a una copia.",
                             "It is rebuilt and checked first; if the app does not answer with it, everything goes back to how it was. A job.", "restaurar, recuperar"), RestoreArgs, D, _restore),
    Tool("house_boot_copy", _d("Start an app with the data of a copy, isolated on the Spark that keeps it. ¿Arranca con la copia?",
                               "It runs with no network but its own loopback, so it cannot read mail nor send anything, and is deleted afterwards. Needs 8 GB free: not with the big model loaded.", "probar la copia"),
         BootArgs, W, _boot, 1800.0),
    Tool("house_reload_model", _d("Load the model again and ask it something. Volver a cargar el modelo.", synonyms="el modelo no contesta, está colgado"), ReloadArgs, W,
         lambda s, a: s.house.reload(a.recipe or (s.house.data.get("wanted") or {}).get("recipe") or s.workshop.return_recipe()), 3600.0),
    Tool("house_pc", _d("The PC somebody handles from far away: is there a way in? Vigilar el PC de casa desde una Spark.",
                        "It is asked every minute through the private network, and every ten for a picture of its screen turned into video. off: it is off, asleep or without a network. ill: it is on and its remote control does not "
                        "answer. watch: its own watch gives signs of life and takes orders. Without arguments it only reads.", "control remoto, Tesla, ordenador apagado, no puedo entrar"), PcArgs, W, _pc),
    Tool("house_pc_order", _d("Switch on the PC of the house, or start its remote control or Windows again. Encender o reiniciar el PC.",
                              "wake needs a network cable on that PC. The others are taken by its own watch within a minute, also when nothing else of it answers.", "despertar, wake on lan, reiniciar el ordenador"), PcOrderArgs, D, _pc_order),
    Tool("house_install", _d("Put the heat brake on every Spark and the lookouts on two others, or refresh them. Poner freno y vigías.",
                             "Two small programs started by cron. The brake lowers the GPU and processor clocks as a Spark gets hot, and pauses heavy work of the workshop folder in the last step; it needs sudo -n for the "
                             "clocks. The lookouts restart Prometheus if it goes silent and tell the phone if its Spark goes off.", "instalar vigilancia, freno térmico"), InstallArgs, W, lambda s, a: s.house.install(a.nodes), 300.0),
    Tool("house_uninstall", _d("Take the brake and the lookouts out of every Spark, clocks back to normal. Quitar freno y vigías."), Empty, W, lambda s, a: s.house.uninstall(), 300.0),
    Tool("house_phone_test", _d("Send a test to the phone; tapping it proves the whole way. Probar los avisos del móvil.", synonyms="notificación de prueba"), Empty, W, lambda s, a: s.house.phone_test()),
    Tool("house_phone_seen", _d("Say that the test was opened on the phone. La prueba se ha abierto en el móvil."), SeenArgs, W, lambda s, a: s.house.phone_seen(a.key)),
]
