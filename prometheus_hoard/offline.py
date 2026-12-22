"""The page opens at once and opens too with no network: text goes compressed and a service worker keeps the shell and the last readings."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable

from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import Response

TEMPLATE = Path(__file__).with_name("sw.js")
SHARED_UI = Path(__file__).with_name("hoard_link") / "ui"
WORKSHOP_UI = Path(__file__).with_name("workshop") / "ui"
HOUSE_UI = Path(__file__).with_name("house") / "ui"
AS_THEY_ARE = re.compile(r"^/(router|api/(files|desktop|copilot/(?!launcher)))\b|\.(png|ico|woff2)$")   # streams, files of a Spark and what is compressed already
HEAVY = ("Escritorio-",)                                                                               # the remote desktop is useless offline


class GzipText(GZipMiddleware):
    async def __call__(self, scope, receive, send):
        plain = scope["type"] == "http" and AS_THEY_ARE.search(scope["path"])
        await (self.app if plain else super().__call__)(scope, receive, send)


def build_mark(static_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in [static_dir / "index.html", TEMPLATE, *sorted(SHARED_UI.rglob("*")), *sorted(WORKSHOP_UI.glob("*")), *sorted(HOUSE_UI.glob("*"))]:
        if path.is_file():
            digest.update(path.name.encode() + path.read_bytes())
    return digest.hexdigest()[:12]


def worker(static_dir: Path, catalog: Iterable[dict[str, Any]]) -> str:
    assets = ["/assets/" + p.name for p in sorted((static_dir / "assets").glob("*")) if not p.name.startswith(HEAVY)] + ["/workshop/ui.js", "/workshop/ui.css", "/house/ui.js", "/house/ui.css", "/house/hoard-theme.css"]
    reads = sorted(t["name"] for t in catalog if (t.get("annotations") or {}).get("readOnlyHint"))
    values = {"__MARK__": build_mark(static_dir), "__ASSETS__": assets, "__READS__": reads}
    text = TEMPLATE.read_text(encoding="utf-8")
    for name, value in values.items():
        text = text.replace(name, json.dumps(value))
    return text


def install(app: Any, static_dir: Path, catalog: Any) -> None:
    """Before ``install_pwa``: this worker answers at /sw.js instead of the shared one."""
    app.add_middleware(GzipText, minimum_size=900, compresslevel=6)
    kept: dict[str, str] = {}

    async def script(request: Request) -> Response:
        mark = build_mark(static_dir)
        if mark not in kept:
            kept.clear()
            kept[mark] = worker(static_dir, catalog())
        return Response(kept[mark], media_type="application/javascript", headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})

    app.add_route("/sw.js", script, methods=["GET", "HEAD"], include_in_schema=False)
