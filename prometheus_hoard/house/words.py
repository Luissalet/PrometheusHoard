"""What the house says, in both languages: short, with the thing, the hour and what to do."""

from __future__ import annotations

import time
from typing import Any

Text = dict[str, str]
DAYS = {"es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"), "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")}


def t(es: str, en: str) -> Text:
    return {"es": es, "en": en}


def hour(ts: float, now: float) -> Text:
    """14:05 for today, «el lunes a las 14:05» for another day of the week."""
    a, b = time.localtime(ts), time.localtime(now)
    clock = time.strftime("%H:%M", a)
    if a[:3] == b[:3]:
        return t(f"a las {clock}", f"at {clock}")
    return t(f"el {DAYS['es'][a.tm_wday]} a las {clock}", f"on {DAYS['en'][a.tm_wday]} at {clock}")


def span(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    return f"{m} min" if m < 90 else f"{seconds / 3600:.0f} h" if m < 60 * 48 else f"{seconds / 86400:.0f} d"


def join(parts: list[str], lang: str) -> str:
    return "" if not parts else parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + (" y " if lang == "es" else " and ") + parts[-1]


def gb(n: float) -> str:
    return f"{n / 1e9:.0f} GB" if n >= 1e10 else f"{n / 1e9:.1f} GB".replace(".", ",")


def pick(text: Any, lang: str) -> str:
    return text.get(lang) or text.get("es") or "" if isinstance(text, dict) else str(text or "")


def going_on(h: dict[str, Any], at: Text, name: str) -> Text:
    """The same while it lasts."""
    hung = h.get("how") in ("hung", "silent")
    es, en = {"cut": ("Se fue la luz {at} y aún no ha vuelto todo", "The power went out {at} and not everything is back yet"), "spark": ("La {name} se apagó {at} y sigue apagada", "{name} went off {at} and is still off"),
              "model": ("El modelo se quedó colgado {at} y aún no ha vuelto" if hung else "El modelo dejó de contestar {at} y aún no ha vuelto", "The model hung {at} and is not back yet" if hung else "The model stopped answering {at} and is not back yet"),
              "queue": ("La cola del modelo se atascó {at} y aún no ha vuelto", "The queue of the model got stuck {at} and is not back yet"),
              "app": ("{name} se colgó {at} y aún no ha vuelto" if hung else "{name} se cayó {at} y aún no ha vuelto", "{name} hung {at} and is not back yet" if hung else "{name} fell {at} and is not back yet"),
              "heat": ("La {name} se calentó {at} y el modelo descansa", "{name} got hot {at} and the model is resting"), "net": ("Internet se fue {at} y no ha vuelto", "The internet went out {at} and is not back"),
              "door": ("La dirección privada falló {at} y aún no ha vuelto", "The private address failed {at} and is not back yet"), "disk": ("La {name} se está quedando sin disco", "{name} is running out of disk"),
              "memory": ("La {name} anda justa de memoria", "{name} is short of memory"), "copy": ("La copia falló {at}", "The copy failed {at}"),
              "pc": ("El {name} dejó de contestar {at} y sigue sin contestar" if h.get("how") == "off" else "Se dejó de poder entrar en el {name} {at} y sigue igual", "The {name} stopped answering {at} and still does not" if h.get("how") == "off" else "The way into the {name} was lost {at} and is not back")}.get(h["kind"], ("{name} falló {at} y sigue así", "{name} failed {at} and it goes on"))
    return t(es.format(at=at["es"], name=name or h["kind"]), en.format(at=at["en"], name=name or h["kind"]))


# ------------------------------------------------------------------ what went wrong and was put right, one clause each for the daily line
def happened(h: dict[str, Any], now: float) -> Text:
    at, kind, name = hour(h["t"], now), h["kind"], h.get("name") or ""
    if not h.get("ended"):
        return going_on(h, at, name)
    took = span(h["ended"] - h["t"])
    if kind == "cut":
        return t(f"Se fue la luz {at['es']} y en {took} todo había vuelto", f"The power went out {at['en']} and everything was back in {took}")
    if kind == "spark":
        return t(f"La {name} se apagó {at['es']} y volvió en {took}", f"{name} went off {at['en']} and was back in {took}")
    if kind == "reboot":
        return t(f"La {name} se reinició {at['es']}", f"{name} restarted {at['en']}")
    if kind == "model":
        what = {"garbage": t("empezó a escribir sin sentido", "started writing nonsense"), "silent": t("se quedó colgado", "hung")}.get(h.get("how") or "", t("dejó de contestar", "stopped answering"))
        return t(f"El modelo {what['es']} {at['es']} y se volvió a cargar", f"The model {what['en']} {at['en']} and was loaded again")
    if kind == "queue":
        return t(f"La cola del modelo se atascó {at['es']} y volvió en {took}", f"The queue of the model got stuck {at['en']} and was back in {took}")
    if kind == "app":
        what = t("se colgó", "hung") if h.get("how") == "hung" else t("se cayó", "fell")
        return t(f"{name} {what['es']} {at['es']} y volvió en {took}", f"{name} {what['en']} {at['en']} and was back in {took}")
    if kind == "heat":
        return t(f"La {name} llegó a {h.get('peak') or 0:.0f} °C {at['es']}; el modelo descansó y siguió", f"{name} reached {h.get('peak') or 0:.0f} °C {at['en']}; the model rested and went on")
    if kind == "brake":
        return t(f"La {name} bajó el ritmo {took} por calor, con {h.get('peak') or 0:.0f} °C de máximo", f"{name} slowed down for {took} because of the heat, peaking at {h.get('peak') or 0:.0f} °C")
    if kind == "net":
        return t(f"Internet se fue {at['es']} durante {took}", f"The internet was out {at['en']} for {took}")
    if kind == "door":
        return t(f"La dirección privada falló {at['es']} y volvió en {took}", f"The private address failed {at['en']} and was back in {took}")
    if kind == "disk":
        if not h.get("freed"):
            return t(f"La {name} se quedaba sin disco {at['es']} y ya hay sitio", f"{name} was running out of disk {at['en']} and there is room again")
        return t(f"La {name} se quedaba sin disco y se liberaron {gb(h['freed'])}", f"{name} was running out of disk and {gb(h['freed'])} were freed")
    if kind == "memory":
        return t(f"La {name} andaba justa de memoria {at['es']} y se recuperó", f"{name} was short of memory {at['en']} and recovered")
    if kind == "pc":
        return t(f"El {name} dejó de contestar {at['es']} y volvió en {took}", f"The {name} stopped answering {at['en']} and was back in {took}") if h.get("how") == "off" else \
            t(f"No se pudo entrar en el {name} {at['es']} durante {took}", f"There was no way into the {name} {at['en']} for {took}")
    if kind == "copy":
        return t(f"La copia falló {at['es']} y salió bien después", f"The copy failed {at['en']} and worked later")
    return t(f"{name or kind} falló {at['es']} y se arregló", f"{name or kind} failed {at['en']} and was put right")
