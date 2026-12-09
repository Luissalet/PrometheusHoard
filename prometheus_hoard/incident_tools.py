"""Incident follow-up actions shared by the browser and the agent API."""

from pydantic import BaseModel, Field

from .hoard_link.agentkit import Tool, ann


class ReviewIncidentArgs(BaseModel):
    incident_id: str = Field(description="Incident ID returned by alerts.")
    reviewed: bool
    note: str = ""


INCIDENT_TOOLS = [
    Tool("incident_review", "Save a note and review status for an incident. Seguimiento de incidencias.",
         ReviewIncidentArgs, ann(),
         lambda services, args: services.alerts.review(args.incident_id, reviewed=args.reviewed, note=args.note)),
]
