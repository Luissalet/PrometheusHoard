"""Routes of the watch page. Reading has its own; every action goes through ``POST /api/ui/call`` like the rest."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .deps import services

router = APIRouter()


@router.get("/api/house")
def status(request: Request):
    """How everything is, what happened and what waits for a person: ``House.status``."""
    return services(request).house.status()


@router.get("/api/house/ready")
def ready(request: Request):
    return services(request).house.ready()
