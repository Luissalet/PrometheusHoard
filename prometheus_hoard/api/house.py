"""Routes of the watch page. Reading has its own; every action goes through ``POST /api/ui/call`` like the rest."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from .deps import services

router = APIRouter()
UI = Path(__file__).resolve().parent.parent / "house" / "ui"
THEME = Path(__file__).resolve().parent.parent / "hoard_link" / "ui"
FILES = {"ui.js": ("house.js", "text/javascript"), "ui.css": ("house.css", "text/css")}


@router.get("/vigilancia", response_class=HTMLResponse)
def page():
    """The page on its own, light enough for a phone with bad coverage: it is what a notice opens."""
    return HTMLResponse((UI / "page.html").read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})


@router.get("/house/{name:path}")
def page_file(name: str):
    if name in FILES:
        file, kind = FILES[name]
        return FileResponse(UI / file, media_type=kind, headers={"Cache-Control": "no-cache"})
    path = (THEME / name).resolve()
    if path.is_relative_to(THEME) and path.is_file() and path.suffix in (".css", ".woff2"):
        return FileResponse(path, headers={"Cache-Control": "no-cache" if path.suffix == ".css" else "public, max-age=2592000"})
    raise HTTPException(404)


@router.get("/api/house")
def status(request: Request):
    """How everything is, what happened and what waits for a person: ``House.status``."""
    return services(request).house.status()


@router.get("/api/house/ready")
def ready(request: Request):
    return services(request).house.ready()


@router.post("/api/house/pc")
def pc(request: Request, body: dict[str, Any]):
    """The watch of the PC comes every minute: ``Pc.pc_beat``."""
    return services(request).house.pc_beat(body)


@router.get("/api/relay")
def relay(request: Request):
    """Who runs Faustus and Hermes, and what another Spark has to go on with: ``Relay.status``."""
    return services(request).relay.status()
