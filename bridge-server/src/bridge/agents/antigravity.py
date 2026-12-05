"""Placeholder CodingAgentAdapter for Google Antigravity (or future agents like T3 Code)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from bridge.agents.base import AgentEvent, CodingAgentAdapter


class AntigravityAdapter(CodingAgentAdapter):
    """Stub adapter reserved for future Google Antigravity local IPC/API integration."""

    async def health(self) -> bool:
        return False

    async def get_active_session_id(self) -> str | None:
        return None

    async def create_session(self) -> str:
        raise NotImplementedError("AntigravityAdapter is not yet wired to a live Antigravity IPC server.")

    async def submit_prompt(self, session_id: str, prompt: str) -> None:
        raise NotImplementedError("AntigravityAdapter is not yet wired to a live Antigravity IPC server.")

    async def respond_permission(
        self,
        session_id: str,
        permission_id: str,
        approve: bool,
    ) -> None:
        raise NotImplementedError("AntigravityAdapter is not yet wired to a live Antigravity IPC server.")

    async def abort_session(self, session_id: str) -> None:
        raise NotImplementedError("AntigravityAdapter is not yet wired to a live Antigravity IPC server.")

    async def stream_events(self) -> AsyncIterator[AgentEvent]:
        if False:  # pragma: no cover
            yield  # type: ignore[misc]
        raise NotImplementedError("AntigravityAdapter event streaming is not yet implemented.")
