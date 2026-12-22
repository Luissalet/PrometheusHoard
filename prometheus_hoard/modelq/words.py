"""What the line says to a person, in Spanish and English: «Tercero, 40 s»."""

from __future__ import annotations

import time
from typing import Any, Optional

ES = ("Primero", "Segundo", "Tercero", "Cuarto", "Quinto", "Sexto", "Séptimo", "Octavo", "Noveno", "Décimo")
EN = ("First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth")
CLASS_NAMES = {
    "person": ("Alguien esperando", "Somebody waiting"), "sight": ("En pantalla", "On screen"), "due": ("Con hora", "With a time"),
    "back": ("De fondo", "Background"), "night": ("De noche", "At night"),
}


def both(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def ordinal(place: int) -> dict[str, str]:
    if 1 <= place <= len(ES):
        return both(ES[place - 1], EN[place - 1])
    suffix = "th" if 10 <= place % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(place % 10, "th")
    return both(f"{place}.º", f"{place}{suffix}")


def span(seconds: Optional[float]) -> dict[str, str]:
    """A time nobody has to work out: seconds in fives, then minutes, then hours."""
    if seconds is None:
        return both("", "")
    s = max(1.0, float(seconds))
    if s < 10:
        text = f"{round(s)} s"
    elif s < 55:
        text = f"{int(round(s / 5) * 5)} s"
    elif s < 3300:
        text = f"{max(1, round(s / 60))} min"
    else:
        text = f"{max(1, round(s / 3600))} h"
    return both(text, text)


def clock_text(at: Optional[float]) -> str:
    return time.strftime("%H:%M", time.localtime(at)) if at else ""


def place_text(place: int, eta_s: Optional[float]) -> dict[str, str]:
    o, t = ordinal(place), span(eta_s)
    return both(f"{o['es']}, {t['es']}" if t["es"] else o["es"], f"{o['en']}, {t['en']}" if t["en"] else o["en"])


def state_text(state: str, *, place: int = 0, eta_s: Optional[float] = None, back_at: Optional[float] = None, why: str = "") -> dict[str, str]:
    if state == "waiting":
        return place_text(place or 1, eta_s)
    if state == "running":
        t = span(eta_s)
        return both(f"En marcha, {t['es']}" if t["es"] else "En marcha", f"Running, {t['en']}" if t["en"] else "Running")
    if state == "paused":
        return both("En pausa", "Paused")
    if state == "away":
        return away_text(why, back_at)
    return both("", "")


def away_text(why: str, back_at: Optional[float]) -> dict[str, str]:
    when = clock_text(back_at)
    if why == "loading":
        t = span(back_at - time.time()) if back_at else both("", "")
        return both("El modelo se está cargando" + (f", {t['es']}" if t["es"] else ""), "The model is loading" + (f", {t['en']}" if t["en"] else ""))
    if why == "down":
        return both("El modelo no responde", "The model is not answering")
    return both("Modelo descargado" + (f", vuelve a las {when}" if when else ""), "Model unloaded" + (f", back at {when}" if when else ""))


def line_text(running: int, waiting: int, paused: int = 0) -> dict[str, str]:
    if not running and not waiting and not paused:
        return both("Libre", "Free")
    es, en = [], []
    if running:
        es.append(f"{running} en marcha")
        en.append(f"{running} running")
    if waiting:
        es.append(f"{waiting} en cola")
        en.append(f"{waiting} waiting")
    if paused:
        es.append(f"{paused} en pausa")
        en.append(f"{paused} paused")
    return both(", ".join(es), ", ".join(en))


def class_name(cls: str) -> dict[str, str]:
    return both(*CLASS_NAMES.get(cls, (cls, cls)))


def error(code: str, text: dict[str, str], **extra: Any) -> dict[str, Any]:
    """An OpenAI-shaped error a chat client can show as it is."""
    return {"error": {"message": text["es"], "message_en": text["en"], "type": code, "code": code, **{k: v for k, v in extra.items() if v is not None}}}
