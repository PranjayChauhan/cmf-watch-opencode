"""Abstract CodingAgentAdapter interface for OpenCode, Antigravity, or future agents."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from bridge.models import AgentStatusValue


@dataclass(frozen=True)
class PermissionAskedEvent:
    """Emitted when an agent pauses awaiting human approval for a tool call."""

    permission_id: str
    session_id: str
    tool: str
    summary: str


@dataclass(frozen=True)
class PermissionClearedEvent:
    """Emitted when a pending permission is resolved (e.g. from desktop or watch)."""

    permission_id: str
    session_id: str | None = None


@dataclass(frozen=True)
class StatusChangedEvent:
    """Emitted when the agent session transitions between idle/running/done/error."""

    status: AgentStatusValue
    message: str
    session_id: str | None = None


@dataclass(frozen=True)
class TextDeltaEvent:
    """Incremental assistant text token/chunk streamed during an agent response."""

    delta: str
    session_id: str | None = None
    message_id: str | None = None


@dataclass(frozen=True)
class ResultReadyEvent:
    """Complete assistant text response emitted at the end of a text part."""

    text: str
    session_id: str | None = None
    message_id: str | None = None


AgentEvent = (
    PermissionAskedEvent
    | PermissionClearedEvent
    | StatusChangedEvent
    | TextDeltaEvent
    | ResultReadyEvent
)


class CodingAgentAdapter(ABC):
    """Pluggable interface wrapping a headless coding agent server."""

    @abstractmethod
    async def health(self) -> bool:
        """Return True if the upstream coding agent server is reachable and healthy."""

    @abstractmethod
    async def get_active_session_id(self) -> str | None:
        """Return the currently active session ID if one exists."""

    @abstractmethod
    async def create_session(self) -> str:
        """Create a new coding agent session and return its ID."""

    @abstractmethod
    async def submit_prompt(self, session_id: str, prompt: str) -> None:
        """Submit a non-blocking prompt to the given session."""

    @abstractmethod
    async def respond_permission(
        self,
        session_id: str,
        permission_id: str,
        approve: bool,
    ) -> None:
        """Resolve a pending permission prompt. Approvals MUST be one-shot (never remembered)."""

    @abstractmethod
    async def abort_session(self, session_id: str) -> None:
        """Emergency-abort the active agent run in the given session."""

    @abstractmethod
    def stream_events(self) -> AsyncIterator[AgentEvent]:
        """Yield normalized AgentEvents from the agent's live SSE/event stream."""

    async def inspect_openapi(self) -> dict[str, Any] | None:
        """Optional live OpenAPI schema inspection on startup."""
        return None

    async def close(self) -> None:
        """Release underlying HTTP/network resources."""
