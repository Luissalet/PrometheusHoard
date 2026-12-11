"""Incident follow-up actions shared by the browser and the agent API."""

import hashlib
import math

from pydantic import BaseModel, Field

from . import APP_ID
from .errors import SparkError
from .hoard_link import fam_know
from .hoard_link.agentkit import Tool, ann


class IncidentArgs(BaseModel):
    incident_id: str = Field(description="Incident ID returned by alerts.")


class VersionedIncidentArgs(IncidentArgs):
    expected_updated: float | None = Field(None, description="Saved review timestamp, or 0 if no review yet. Reject concurrent changes.")


class ReviewIncidentArgs(VersionedIncidentArgs):
    reviewed: bool
    note: str = ""


def incident_context(services, args: IncidentArgs) -> dict:
    item, overlaps = services.alerts.related_outages(args.incident_id)
    nodes = services.alerts.incident_nodes(item)
    now = services.alerts.clock()
    ended = item.get("ended")
    status = "open" if not ended else "gone" if item.get("note") == "gone" else "recovered"
    # Assign whole minute buckets to exactly one window. Include the current partial minute.
    start = math.floor(item["started"] / 60) * 60
    stop = max(start + 60, math.ceil((ended or now) / 60) * 60)
    windows = [("before", start - 900, start), ("during", start, stop)]
    if ended and now >= stop:
        windows.append(("after", stop, min(stop + 900, math.floor(now / 60) * 60 + 60)))
    services.metrics.flush()
    periods = []
    for phase, first, until in windows:
        # stats() includes the upper endpoint, so stop just before the next bucket.
        stats = services.metrics.stats(nodes, first, until - 1)
        periods.append({"phase": phase, "start": first, "until": until, "stats": stats})
    for other in overlaps:
        other["uri"] = f"hoard://{APP_ID}/incident/{other['id']}"
    return {"uri": f"hoard://{APP_ID}/incident/{item['id']}", "status": status, "as_of": now,
            "incident": item, "nodes": nodes, "periods": periods, "overlaps": overlaps,
            "gpu_events": services.xid.around(nodes, item["started"], ended, now)}


def publish_incident(services, args: VersionedIncidentArgs) -> dict:
    item = services.alerts.get(args.incident_id)
    review = item.get("review") or {}
    if args.expected_updated is not None and review.get("updated", 0) != args.expected_updated:
        raise SparkError("conflict", "This review changed before publication. No note was sent.")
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
    Tool("incident_context", "Compare Spark metrics, GPU events and overlapping outages. Diagnóstico de incidencias.\n"
         "Minute buckets: up to 15 minutes before and after, plus all affected minutes. Missing readings are unknown.\n"
         "Sinónimos: caídas, métricas, averías simultáneas, recuperación", IncidentArgs, ann(read_only=True), incident_context),
    Tool("incident_review", "Save a note and review status for an incident. Seguimiento de incidencias.",
         ReviewIncidentArgs, ann(idempotent=True),
         lambda services, args: services.alerts.review(args.incident_id, reviewed=args.reviewed, note=args.note,
                                                      expected_updated=args.expected_updated)),
    Tool("incident_publish", "Publish a saved incident note as a procedure in central memory. Publicar nota.",
         VersionedIncidentArgs, ann(idempotent=True, open_world=True), publish_incident, 15),
]
