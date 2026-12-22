"""Read-only family routes for cluster details."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from . import APP_ID
from .config import NODE_ID
from .errors import SparkError
from .hoard_link import fam_known, fam_open, fam_related
from .hoard_link.related_element import RELATED_JS
from .recipes import NAME

PREFIX = f"hoard://{APP_ID}/"


def _saved_title(service, uri: str) -> str | None:
    if not uri.startswith(PREFIX):
        return None
    kind, _, identity = uri[len(PREFIX):].partition("/")
    try:
        if kind == "node" and NODE_ID.fullmatch(identity):
            node = service.cluster.nodes.get(identity)
            return node.conf["name"] if node else None
        if kind == "incident":
            return service.alerts.get(identity)["name"]
        if kind == "plan":
            return service.plans.get(identity)["reason"] or None
        if kind == "recipe" and NAME.fullmatch(identity):
            return service.recipes.load(identity)["title"]
    except SparkError:
        return None
    return None


def related_for(service, uri: str) -> dict:
    title = _saved_title(service, uri)
    if title is None:
        return fam_related.declined()
    if len(fam_related.query_for(title)["terms"]) < 2:
        return fam_related.related()
    result = fam_related.related(uri=uri, title=title, exclude_app=APP_ID, limit=6, timeout_s=5.0)
    # The shared related panel uses app URLs as fallback links. This app opens
    # each result through the family opener, which validates the resolved URL.
    return {**result, "apps": [{k: v for k, v in app.items() if k != "url"} for app in result.get("apps", [])]}


def install_family_views(app: FastAPI) -> None:
    fam_open.install_fastapi(app)
    fam_known.install_fastapi(app)

    @app.get(fam_related.SCRIPT_PATH, include_in_schema=False)
    def related_script():
        return Response(RELATED_JS, media_type="application/javascript", headers={"Cache-Control": "no-cache"})

    @app.get(fam_related.RELATED_PATH, include_in_schema=False)
    def related(request: Request, uri: str = ""):
        return JSONResponse(related_for(request.app.state.services, uri), headers={"Cache-Control": "no-store"})
