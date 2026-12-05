"""Coding agent adapter registry."""

from __future__ import annotations

from bridge.agents.antigravity import AntigravityAdapter
from bridge.agents.base import (
    AgentEvent,
    CodingAgentAdapter,
    PermissionAskedEvent,
    PermissionClearedEvent,
    StatusChangedEvent,
)
from bridge.agents.opencode import OpenCodeAdapter
from bridge.config import BridgeSettings


def create_agent_adapter(settings: BridgeSettings) -> CodingAgentAdapter:
    """Instantiate the configured CodingAgentAdapter."""
    if settings.agent_provider == "opencode":
        return OpenCodeAdapter(
            base_url=settings.opencode_base_url,
            username=settings.opencode_server_username,
            password=settings.opencode_server_password,
            timeout_sec=settings.opencode_request_timeout_sec,
            api_mode=settings.opencode_api_mode,
            provider_id=settings.opencode_provider_id,
            model_id=settings.opencode_model_id,
        )
    if settings.agent_provider == "antigravity":
        return AntigravityAdapter()
    raise ValueError(f"Unsupported AGENT_PROVIDER: {settings.agent_provider!r}")


__all__ = [
    "AgentEvent",
    "AntigravityAdapter",
    "CodingAgentAdapter",
    "OpenCodeAdapter",
    "PermissionAskedEvent",
    "PermissionClearedEvent",
    "StatusChangedEvent",
    "create_agent_adapter",
]
