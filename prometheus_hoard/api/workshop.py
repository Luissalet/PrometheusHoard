"""Routes of the workshop page. Reading and uploading have their own; everything else goes through ``POST /api/ui/call`` like the rest."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from .deps import services

router = APIRouter()
UI = Path(__file__).resolve().parent.parent / "workshop" / "ui"
PAGE_FILES = {"ui.js": ("workshop.js", "text/javascript"), "ui.css": ("workshop.css", "text/css")}


@router.get("/workshop/{name}")
def page_file(name: str):
    """The page itself, as a module any shell can mount (this app's own and the Hub's): see the top of ``workshop/ui/workshop.js``."""
    if name not in PAGE_FILES:
        raise HTTPException(404)
    file, kind = PAGE_FILES[name]
    return FileResponse(UI / file, media_type=kind, headers={"Cache-Control": "no-cache"})


@router.get("/api/workshop")
def status(request: Request):
    """What each Spark is for now, the change under way, when the model comes back and the heavy work: ``Workshop.status``."""
    return services(request).workshop_status()


@router.get("/api/workshop/kinds")
def kinds(request: Request):
    s = services(request)
    return {"kinds": s.tasks.kinds.list(), "installed": s.tasks.installed}


@router.post("/api/workshop/files")
def upload(request: Request, files: list[UploadFile] = File(...)):
    """Files for a heavy task: ``{files: [{upload, name, size}]}``; pass each ``upload`` in ``inputs``."""
    s = services(request)
    return {"files": [s.tasks.upload(f.filename or "file", f.file) for f in files]}


@router.get("/api/workshop/tasks/{task}")
def task(request: Request, task: str, lines: int = 40):
    s = services(request)
    s.tasks.tick()
    return s.tasks.view(s.tasks.get(task), log_lines=max(0, min(lines, 400)))
