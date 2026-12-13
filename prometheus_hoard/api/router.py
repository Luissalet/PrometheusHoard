"""The request router as an OpenAI-compatible server: ``<this app>/router/v1``.

``GET /router/v1/models`` lists every model some replica serves. Any ``POST /router/v1/<path>`` (chat/completions, completions,
responses, embeddings, messages...) goes to the best replica of the model named in the body (``Router.rank``); when that replica
cannot be reached or answers 5xx before sending anything, the next one is tried. Streaming answers are passed through as they come.
The chosen replica is named in the ``X-Prometheus-Replica`` header. ``GET /api/router`` is the routing table for the page."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from .deps import services

router = APIRouter()
PASS_HEADERS = ("authorization", "content-type", "accept", "anthropic-version", "x-api-key", "openai-organization")


def _error(status: int, message: str, code: str) -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": "router_error", "code": code}}, status_code=status)


@router.get("/api/router")
def router_status(request: Request):
    return services(request).router.status()


@router.get("/router/v1/models")
def models(request: Request):
    r = services(request).router
    groups = r.groups()
    return {"object": "list", "data": [{"id": name, "object": "model", "owned_by": "prometheus-router",
                                        "replicas": [x["key"] for x in reps]} for name, reps in sorted(groups.items())]}


@router.post("/router/v1/{path:path}")
async def forward(request: Request, path: str):
    r = services(request).router
    raw = await request.body()
    try:
        body: Any = json.loads(raw) if raw else {}
    except ValueError:
        return _error(400, "The body must be JSON.", "invalid_json")
    model = body.get("model", "") if isinstance(body, dict) else ""
    rank = await run_in_threadpool(r.rank, model)
    order = r.order(rank)
    if not order:
        return _error(404, f"No server serves {model or 'a default model'}; known: {', '.join(rank['known_models']) or 'none'}.", "model_not_found")
    headers = {k: v for k, v in request.headers.items() if k.lower() in PASS_HEADERS}
    tried: list[str] = []
    last_error = ""
    for cand in order:
        payload = raw
        if isinstance(body, dict) and cand["served"] and body.get("model") != cand["served"]:
            payload = json.dumps({**body, "model": cand["served"]}).encode()
        client = httpx.AsyncClient(timeout=httpx.Timeout(connect=3.0, read=None, write=60.0, pool=5.0), transport=r.transport)
        r.started(cand["key"], rank["model"], rank, list(tried))
        t0 = time.monotonic()
        try:
            req = client.build_request("POST", f"{cand['base_url']}/{path}", content=payload,
                                       headers={**headers, "content-type": headers.get("content-type", "application/json")})
            resp = await client.send(req, stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError, httpx.PoolTimeout, httpx.ReadError) as exc:
            r.finished(cand["key"])
            r.failed(cand["key"], f"{type(exc).__name__}: {exc}"[:200])
            await client.aclose()
            tried.append(cand["key"])
            last_error = str(exc)
            continue
        if resp.status_code >= 500 and cand is not order[-1]:
            text = (await resp.aread())[:200].decode("utf-8", "replace")
            await resp.aclose()
            await client.aclose()
            r.finished(cand["key"])
            r.failed(cand["key"], f"HTTP {resp.status_code}: {text}")
            tried.append(cand["key"])
            last_error = f"HTTP {resp.status_code}"
            continue
        r.recovered(cand["key"])
        key = cand["key"]

        async def relay(resp=resp, client=client, key=key):
            try:
                async for chunk in resp.aiter_raw():
                    yield chunk
            finally:
                await resp.aclose()
                await client.aclose()
                r.finished(key)

        out_headers = {"X-Prometheus-Replica": key, "X-Prometheus-Router-Ms": str(int((time.monotonic() - t0) * 1000))}
        if tried:
            out_headers["X-Prometheus-Skipped"] = ",".join(tried)
        return StreamingResponse(relay(), status_code=resp.status_code, headers=out_headers,
                                 media_type=resp.headers.get("content-type", "application/json"))
    return _error(502, f"No replica of {rank['model']} answered ({', '.join(tried)}): {last_error[:160]}", "all_replicas_failed")
