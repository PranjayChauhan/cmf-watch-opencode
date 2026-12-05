"""Tests for GET /health and Bearer token authentication on /api/v1/* endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from bridge.agents.base import AgentEvent, CodingAgentAdapter
from bridge.config import BridgeSettings
from bridge.main import create_app
from bridge.watch_transport.mock import MockWatchTransport


class StubAgent(CodingAgentAdapter):
    def __init__(self, healthy: bool = True) -> None:
        self.healthy = healthy
        self.prompts: list[tuple[str, str]] = []
        self.aborts: list[str] = []

    async def health(self) -> bool:
        return self.healthy

    async def get_active_session_id(self) -> str | None:
        return "ses_1"

    async def create_session(self) -> str:
        return "ses_new"

    async def submit_prompt(self, session_id: str, prompt: str) -> None:
        self.prompts.append((session_id, prompt))

    async def respond_permission(self, session_id: str, permission_id: str, approve: bool) -> None:
        return None

    async def abort_session(self, session_id: str) -> None:
        self.aborts.append(session_id)

    async def stream_events(self) -> AsyncIterator[AgentEvent]:
        if False:
            yield  # type: ignore[misc]


def _make_settings() -> BridgeSettings:
    return BridgeSettings(
        bridge_api_key="super-secret-test-key",
        watch_transport="mock",
    )


@pytest.mark.asyncio
async def test_health_endpoint_reports_agent_ok_and_unreachable() -> None:
    agent = StubAgent(healthy=True)
    transport = MockWatchTransport()
    app = create_app(
        settings=_make_settings(),
        agent=agent,
        transport=transport,
        start_background_tasks=False,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {
            "bridge": "ok",
            "agent": "ok",
            "sse_connected": False,
            "watch_transport": "mock",
            "pending_permissions": 0,
        }

        agent.healthy = False
        resp2 = await client.get("/health")
        assert resp2.status_code == 200
        assert resp2.json()["agent"] == "unreachable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/v1/prompt", {"prompt": "run tests"}),
        ("POST", "/api/v1/permissions/perm_1/approve", None),
        ("POST", "/api/v1/permissions/perm_1/reject", None),
        ("POST", "/api/v1/sessions/ses_1/abort", None),
        ("POST", "/api/v1/debug/simulate-watch-action", {"payload": {"t": "ping"}}),
    ],
)
async def test_api_v1_rejects_missing_or_invalid_bearer_token(
    method: str,
    path: str,
    body: dict | None,
) -> None:
    app = create_app(
        settings=_make_settings(),
        agent=StubAgent(),
        transport=MockWatchTransport(),
        start_background_tasks=False,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Missing Authorization header
        r_missing = await client.request(method, path, json=body)
        assert r_missing.status_code == 401

        # Wrong token
        r_wrong = await client.request(
            method,
            path,
            json=body,
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert r_wrong.status_code == 401

        # Wrong scheme
        r_scheme = await client.request(
            method,
            path,
            json=body,
            headers={"Authorization": "Basic dXNlcjpwYXNz"},
        )
        assert r_scheme.status_code == 401


@pytest.mark.asyncio
async def test_api_v1_accepts_valid_bearer_token() -> None:
    agent = StubAgent()
    app = create_app(
        settings=_make_settings(),
        agent=agent,
        transport=MockWatchTransport(),
        start_background_tasks=False,
    )
    headers = {"Authorization": "Bearer super-secret-test-key"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post("/api/v1/prompt", json={"prompt": "pytest"}, headers=headers)
        assert resp.status_code == 200
        assert resp.json() == {"session_id": "ses_1", "status": "queued"}
        assert agent.prompts == [("ses_1", "pytest")]

        abort_resp = await client.post("/api/v1/sessions/ses_1/abort", headers=headers)
        assert abort_resp.status_code == 200
        assert abort_resp.json() == {"session_id": "ses_1", "status": "aborted"}
        assert agent.aborts == ["ses_1"]
