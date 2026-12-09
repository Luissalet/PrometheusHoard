"""Shared helpers for the routers: the services object and a bridge to the agent tools (the UI calls the same handlers)."""

from __future__ import annotations

from typing import Any

from fastapi import Request

from ..agent_tools import TOOLS as CORE_TOOLS
from ..hoard_link.agentkit import call_tool as dispatch
from ..hoard_link.agentkit import tool_catalog as catalog
from ..hoard_link.agentkit import uncapped
from ..incident_tools import INCIDENT_TOOLS
from ..services import Services


TOOLS_BY_NAME = {tool.name: tool for tool in (*CORE_TOOLS, *INCIDENT_TOOLS)}


def tool_catalog() -> list[dict[str, Any]]:
    return catalog(list(TOOLS_BY_NAME.values()))


def call_tool(services: Services, name: str, arguments: dict[str, Any] | None = None) -> Any:
    return dispatch(TOOLS_BY_NAME, services, name, arguments)


def services(request: Request) -> Services:
    return request.app.state.services


def tool(request: Request, name: str, arguments: dict[str, Any] | None = None) -> Any:
    with uncapped():
        return call_tool(services(request), name, arguments)
