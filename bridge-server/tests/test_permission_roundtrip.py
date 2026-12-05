"""Integration tests for SSE permission roundtrip, watch actions, and exponential backoff reconnect."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest

from bridge.agents.base import (
    AgentEvent,
    CodingAgentAdapter,
    PermissionAskedEvent,
    StatusChangedEvent,
)
from bridge.agents.opencode import OpenCodeAdapter
from bridge.config import BridgeSettings
from bridge.main import create_app
from bridge.models import ABI_MSG_MAX_BYTES, encode_watch_message
from bridge.sse_watcher import BridgeCoordinator, SSEWatcher
from bridge.state import BridgeState
from bridge.watch_transport.mock import MockWatchTransport


class FlakySSEAgent(CodingAgentAdapter):
    """Emits controlled stream drops followed by a live permission event."""

    def __init__(self, fail_attempts: int = 3) -> None:
        self.fail_attempts = fail_attempts
        self.attempts = 0
        self.permission_calls: list[tuple[str, str, bool]] = []
        self.abort_calls: list[str] = []

    async def health(self) -> bool:
        return True

    async def get_active_session_id(self) -> str | None:
        return "ses_live"

    async def create_session(self) -> str:
        return "ses_live"

    async def submit_prompt(self, session_id: str, prompt: str) -> None:
        return None

    async def respond_permission(self, session_id: str, permission_id: str, approve: bool) -> None:
        self.permission_calls.append((session_id, permission_id, approve))

    async def abort_session(self, session_id: str) -> None:
        self.abort_calls.append(session_id)

    async def stream_events(self) -> AsyncIterator[AgentEvent]:
        self.attempts += 1
        if self.attempts <= self.fail_attempts:
            raise ConnectionError(f"Simulated SSE drop #{self.attempts}")
        yield PermissionAskedEvent(
            permission_id="perm_after_reconnect",
            session_id="ses_live",
            tool="bash",
            summary="pytest -v",
        )


@pytest.mark.asyncio
async def test_permission_sse_to_watch_approve_and_reject_roundtrip() -> None:
    """Verify full OpenCode SSE -> BridgeState -> MockWatchTransport -> Approve/Reject -> clear."""
    opencode_requests: list[tuple[str, str, dict | None]] = []

    def opencode_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        opencode_requests.append((request.method, request.url.path, body))
        if request.url.path == "/global/health":
            return httpx.Response(200, json={"healthy": True})
        if request.url.path.startswith("/session/ses_100/permissions/"):
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/session/ses_100/abort":
            return httpx.Response(200, json={"aborted": True})
        return httpx.Response(404)

    http_client = httpx.AsyncClient(
        base_url="http://127.0.0.1:4096",
        auth=httpx.BasicAuth("opencode", "pw"),
        transport=httpx.MockTransport(opencode_handler),
    )
    adapter = OpenCodeAdapter(
        base_url="http://127.0.0.1:4096",
        username="opencode",
        password="pw",
        api_mode="v1",
        client=http_client,
    )
    transport = MockWatchTransport()
    settings = BridgeSettings(
        bridge_api_key="test-key",
        watch_transport="mock",
        watch_summary_max_chars=120,
    )
    app = create_app(
        settings=settings,
        agent=adapter,
        transport=transport,
        start_background_tasks=False,
    )
    coordinator: BridgeCoordinator = app.state.coordinator
    state: BridgeState = app.state.bridge_state

    # 1. Simulated OpenCode SSE permission event with a very long summary (> 120 chars)
    long_cmd = "Run pytest " + ("--verbose " * 20)
    await coordinator.handle_agent_event(
        PermissionAskedEvent(
            permission_id="perm_123",
            session_id="ses_100",
            tool="bash",
            summary=long_cmd,
        )
    )
    assert state.pending_count == 1
    assert len(transport.sent_messages) == 1
    perm_msg = transport.sent_messages[-1]
    assert perm_msg["t"] == "perm"
    assert perm_msg["id"] == "perm_123"
    assert perm_msg["tool"] == "bash"
    assert len(perm_msg["m"]) <= 120
    assert len(encode_watch_message(perm_msg)) <= ABI_MSG_MAX_BYTES

    # 2. Simulated watch Approve action via debug endpoint -> response="once", remember=False + clear
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as api_client:
        resp = await api_client.post(
            "/api/v1/debug/simulate-watch-action",
            headers={"Authorization": "Bearer test-key"},
            json={"payload": {"t": "resp", "id": "perm_123", "a": "approve"}},
        )
        assert resp.status_code == 200
        assert resp.json()["handled"] is True

    assert state.pending_count == 0
    assert (
        "POST",
        "/session/ses_100/permissions/perm_123",
        {"response": "once", "remember": False},
    ) in opencode_requests
    assert transport.sent_messages[-1] == {"t": "clear", "id": "perm_123"}

    # 3. Simulated second permission -> watch Reject -> response="reject", remember=False + clear
    await coordinator.handle_agent_event(
        PermissionAskedEvent(
            permission_id="perm_456",
            session_id="ses_100",
            tool="edit",
            summary="Edit config.py",
        )
    )
    handled = await coordinator.handle_watch_message({"t": "resp", "id": "perm_456", "a": "reject"})
    assert handled is True
    assert state.pending_count == 0
    assert (
        "POST",
        "/session/ses_100/permissions/perm_456",
        {"response": "reject", "remember": False},
    ) in opencode_requests
    assert transport.sent_messages[-1] == {"t": "clear", "id": "perm_456"}

    # 4. Simulated watch Ping re-syncs status + active pending permission
    await coordinator.handle_agent_event(
        StatusChangedEvent(status="running", message="Working", session_id="ses_100")
    )
    await coordinator.handle_agent_event(
        PermissionAskedEvent(
            permission_id="perm_789",
            session_id="ses_100",
            tool="bash",
            summary="git status",
        )
    )
    before_ping = len(transport.sent_messages)
    await coordinator.handle_watch_message({"t": "ping"})
    after_ping = transport.sent_messages[before_ping:]
    assert after_ping[0]["t"] == "status"
    assert after_ping[0]["s"] == "running"
    assert after_ping[1]["t"] == "perm"
    assert after_ping[1]["id"] == "perm_789"

    # 5. Simulated watch Abort calls OpenCode /abort and sends idle/Aborted status
    await coordinator.handle_watch_message({"t": "abort"})
    assert ("POST", "/session/ses_100/abort", {}) in opencode_requests
    assert transport.sent_messages[-1] == {"t": "status", "s": "idle", "m": "Aborted"}

    await http_client.aclose()


@pytest.mark.asyncio
async def test_sse_watcher_reconnects_with_exponential_backoff() -> None:
    """Verify SSEWatcher retries dropped streams with exponential backoff (1s, 2s, 4s...) and recovers."""
    agent = FlakySSEAgent(fail_attempts=3)
    transport = MockWatchTransport()
    state = BridgeState()
    settings = BridgeSettings(watch_transport="mock")
    coordinator = BridgeCoordinator(settings=settings, state=state, agent=agent, transport=transport)

    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)
        if len(sleep_calls) >= 4:
            watcher.stop()
        await asyncio.sleep(0)

    watcher = SSEWatcher(
        coordinator=coordinator,
        initial_backoff_sec=1.0,
        max_backoff_sec=5.0,
        sleep_fn=fake_sleep,
    )
    await watcher.run()

    # 3 consecutive failures -> 1.0, 2.0, 4.0; then 4th attempt yields event and resets delay to 1.0
    assert sleep_calls[:3] == [1.0, 2.0, 4.0]
    assert sleep_calls[3] == 1.0
    assert state.pending_count == 1
    assert any(m.get("t") == "perm" and m.get("id") == "perm_after_reconnect" for m in transport.sent_messages)
