"""Routes of the model queue for the page and the rest of the family. The queue itself answers on its own port (``modelq/door.py``)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .deps import services

router = APIRouter()


@router.get("/api/model/queue")
def queue(request: Request):
    """``{state, running, waiting, paused, text, today}``: who has the model now and who waits for it."""
    return services(request).modelq.queue()


@router.get("/api/model/spend")
def spend(request: Request, days: int = 1, app: str = ""):
    """What each app and each of its functions has spent since that many days ago (1 = today), and what it was good for."""
    return services(request).modelq.spend(max(1, min(days, 366)), app)


@router.get("/api/model/recent")
def recent(request: Request, limit: int = 50, app: str = ""):
    return {"ok": True, "calls": services(request).modelq.recent(max(1, min(limit, 500)), app)}


@router.post("/api/model/{what}")
async def do(request: Request, what: str):
    """``cancel {ticket}``, ``pace {app, task?, pace}``, ``served {work, kept, discarded}``."""
    try:
        args: Any = await request.json()
    except ValueError:
        args = None
    if not isinstance(args, dict):
        return JSONResponse({"ok": False, "error": "the body must be a JSON object"}, status_code=400)
    try:
        status, out = await run_in_threadpool(services(request).modelq.do, what, args)
    except RuntimeError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=503)
    return JSONResponse(out, status_code=status)
