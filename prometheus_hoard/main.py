"""FastAPI application factory: request guard, API routers, static SPA (guard, error envelope, PWA and SPA come from Hoard Link)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import APP_ID, SERVICE, __version__, offline
from . import family_materials, family_proposals
from .agent_tools import TOOLS, call_tool, tool_catalog, uncapped
from .api import ROUTERS
from .api.agent import build_router, route_link_health
from .config import Config
from .errors import SparkError
from .family_views import install_family_views
from .hoard_link import fam_proposals, family
from .hoard_link.agentkit import format_issues, issues_of
from .hoard_link.guard import install_guard
from .hoard_link.service import health_router, install_error_handlers, install_pwa, install_spa
from .services import Services

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(config: Config | None = None, services: Services | None = None) -> FastAPI:
    config = config or (services.config if services else Config.from_env())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = services or Services(config)
        app.state.services = svc
        svc.start()
        logging.getLogger("prometheus").info("Prometheus's Hoard %s - data in %s", __version__, config.data_dir)
        try:
            yield
        finally:
            app.state.proposals.close()
            svc.stop()

    app = FastAPI(title="Prometheus's Hoard", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.config = config
    family.configure(APP_ID, str(config.data_dir), token_file=str(config.token_path))
    app.middleware("http")(route_link_health)
    install_guard(app, port_getter=lambda: config.port, allowed_env="PROMETHEUS_ALLOWED_HOSTS", allowed_hosts=config.allowed_hosts)
    install_error_handlers(app)

    @app.exception_handler(SparkError)
    async def spark_error(_: Request, exc: SparkError):
        return JSONResponse(exc.to_dict(), status_code=exc.status)

    @app.exception_handler(ValidationError)
    async def model_error(_: Request, exc: ValidationError):
        return JSONResponse({"error": format_issues(exc), "code": "invalid_arguments", "issues": issues_of(exc)}, status_code=400)

    @app.exception_handler(ValueError)
    async def value_error(_: Request, exc: ValueError):
        return JSONResponse({"error": str(exc), "code": "invalid"}, status_code=400)

    app.include_router(health_router(SERVICE, __version__, extra=lambda: _health(app)))
    for router in ROUTERS:
        app.include_router(router)
    def run(svc, name, arguments):
        with uncapped():
            return call_tool(svc, name, arguments)

    proposals = family_proposals.build(config.data_dir, lambda: app.state.services, tools=TOOLS, call=run)
    app.state.proposals = proposals
    app.include_router(build_router(proposals))
    fam_proposals.install_fastapi(app, proposals)
    family_materials.install(app)
    install_family_views(app)
    offline.install(app, STATIC_DIR, tool_catalog)
    install_pwa(app, name="Prometheus's Hoard", short_name="Prometheus", theme="#2a2a29", background="#212120", cache="prometheus-hoard-assets",
                lang="es", static_dir=STATIC_DIR, version=__version__)
    install_spa(app, STATIC_DIR)
    return app


def _health(app: FastAPI) -> dict:
    svc = getattr(app.state, "services", None)
    return svc.health() if svc else {}
