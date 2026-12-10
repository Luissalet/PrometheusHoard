"""Incident follow-up actions shared by the browser and the agent API."""

import hashlib

from pydantic import BaseModel, Field

from . import APP_ID
from .errors import SparkError
from .hoard_link import fam_know
from .hoard_link.agentkit import Tool, ann


class IncidentArgs(BaseModel):
    incident_id: str = Field(description="Incident ID returned by alerts.")


class ReviewIncidentArgs(IncidentArgs):
    reviewed: bool
    note: str = ""


def publish_incident(services, args: IncidentArgs) -> dict:
    item = services.alerts.get(args.incident_id)
    review = item.get("review") or {}
    text = str(review.get("note") or "").strip()
    if not text:
        raise SparkError("invalid", "Save an incident note before publishing.")
    uri = f"hoard://{APP_ID}/procedure/{item['id']}"
    origin = f"hoard://{APP_ID}/incident/{item['id']}"
    title = item["name"]
    digest = hashlib.sha256(f"{title}\0{text}".encode()).hexdigest()
    key = f"incident:{item['id']}:{review['updated']}:{digest}"
    result = fam_know.remember({"uri": uri, "kind": "procedure", "title": title, "text": text,
                                "by_app": APP_ID, "meta": {"incident_uri": origin}},
                               idempotency_key=key, timeout_s=10)
    return {**result, "uri": uri}


INCIDENT_TOOLS = [
    Tool("incident_review", "Save a note and review status for an incident. Seguimiento de incidencias.",
         ReviewIncidentArgs, ann(idempotent=True),
         lambda services, args: services.alerts.review(args.incident_id, reviewed=args.reviewed, note=args.note)),
    Tool("incident_publish", "Publish a saved incident note as a procedure in central memory. Publicar nota.",
         IncidentArgs, ann(idempotent=True, open_world=True), publish_incident, 15),
]
