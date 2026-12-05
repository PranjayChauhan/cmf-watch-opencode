"""Tests for OpenCodeAdapter (v1 + v2 HTTP/SSE) and Wp2AppsCliTransport safety guards."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest

from bridge.agents.base import PermissionAskedEvent, PermissionClearedEvent, StatusChangedEvent
from bridge.agents.opencode import OpenCodeAdapter, parse_opencode_sse_payload
from bridge.watch_transport.wp2apps_cli import Wp2AppsCliTransport


@pytest.mark.asyncio
async def test_opencode_v1_endpoints_basic_auth_and_one_shot_permissions() -> None:
    recorded: list[tuple[str, str, dict | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization")
        body = json.loads(request.content.decode()) if request.content else None
        recorded.append((request.method, request.url.path, body, auth))

        if request.url.path == "/global/health":
            return httpx.Response(200, json={"healthy": True})
        if request.url.path == "/session/status":
            return httpx.Response(200, json={"ses_42": {"type": "busy"}})
        if request.url.path == "/session":
            return httpx.Response(200, json={"id": "ses_created"})
        if request.url.path == "/session/ses_42/prompt_async":
            return httpx.Response(204)
        if request.url.path.startswith("/session/ses_42/permissions/"):
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/session/ses_42/abort":
            return httpx.Response(200, json={"aborted": True})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(
        base_url="http://127.0.0.1:4096",
        auth=httpx.BasicAuth("opencode", "s3cr3t"),
        transport=transport,
    )
    adapter = OpenCodeAdapter(
        base_url="http://127.0.0.1:4096",
        username="opencode",
        password="s3cr3t",
        api_mode="v1",
        client=client,
    )

    assert await adapter.health() is True
    assert await adapter.get_active_session_id() == "ses_42"
    assert await adapter.create_session() == "ses_created"
    await adapter.submit_prompt("ses_42", "run pytest")
    await adapter.respond_permission("ses_42", "perm_1", approve=True)
    await adapter.respond_permission("ses_42", "perm_2", approve=False)
    await adapter.abort_session("ses_42")
    await client.aclose()

    expected_auth = "Basic " + base64.b64encode(b"opencode:s3cr3t").decode()
    assert all(auth == expected_auth for _, _, _, auth in recorded)

    # Verify exact safety payload: response="once", remember=False
    assert ("POST", "/session/ses_42/permissions/perm_1", {"response": "once", "remember": False}, expected_auth) in recorded
    assert ("POST", "/session/ses_42/permissions/perm_2", {"response": "reject", "remember": False}, expected_auth) in recorded
    assert ("POST", "/session/ses_42/abort", {}, expected_auth) in recorded


@pytest.mark.asyncio
async def test_opencode_v1_sse_stream_parsing() -> None:
    sse_body = (
        'data: {"type":"session.status","properties":{"sessionID":"ses_1","status":{"type":"busy"}}}\n\n'
        'data: {"type":"permission.updated","properties":{"id":"perm_99","sessionID":"ses_1","type":"bash","title":"Run pytest?"}}\n\n'
        'data: {"type":"permission.replied","properties":{"requestID":"perm_99","sessionID":"ses_1","reply":"once"}}\n\n'
        'data: {"type":"session.idle","properties":{"sessionID":"ses_1"}}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/event"
        return httpx.Response(200, text=sse_body, headers={"Content-Type": "text/event-stream"})

    client = httpx.AsyncClient(base_url="http://127.0.0.1:4096", transport=httpx.MockTransport(handler))
    adapter = OpenCodeAdapter(base_url="http://127.0.0.1:4096", api_mode="v1", client=client)

    events = [ev async for ev in adapter.stream_events()]
    await client.aclose()

    assert events == [
        StatusChangedEvent(status="running", message="Processing...", session_id="ses_1"),
        PermissionAskedEvent(permission_id="perm_99", session_id="ses_1", tool="bash", summary="Run pytest?"),
        PermissionClearedEvent(permission_id="perm_99", session_id="ses_1"),
        StatusChangedEvent(status="done", message="Done", session_id="ses_1"),
    ]


@pytest.mark.asyncio
async def test_opencode_v2_auto_detection_and_reply_endpoints() -> None:
    recorded: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.url.path == "/openapi.json":
            return httpx.Response(200, json={"openapi": "3.1.0", "paths": {"/api/info": {}, "/api/event": {}}})
        if request.url.path == "/api/info":
            return httpx.Response(200, json={"ready": True})
        if request.url.path == "/api/session/ses_v2/prompt":
            return httpx.Response(204)
        if request.url.path == "/api/session/ses_v2/permission/perm_v2/reply":
            return httpx.Response(204)
        if request.url.path == "/api/session/ses_v2/interrupt":
            return httpx.Response(200, json={"interrupted": True})
        return httpx.Response(404)

    client = httpx.AsyncClient(base_url="http://127.0.0.1:4096", transport=httpx.MockTransport(handler))
    adapter = OpenCodeAdapter(base_url="http://127.0.0.1:4096", api_mode="auto", client=client)

    assert await adapter.health() is True
    await adapter.submit_prompt("ses_v2", "hello v2")
    await adapter.respond_permission("ses_v2", "perm_v2", approve=True)
    await adapter.abort_session("ses_v2")
    await client.aclose()

    assert ("POST", "/api/session/ses_v2/prompt", {"text": "hello v2"}) in recorded
    assert ("POST", "/api/session/ses_v2/permission/perm_v2/reply", {"decision": "once"}) in recorded
    assert ("POST", "/api/session/ses_v2/interrupt", {}) in recorded


def test_parse_opencode_v2_sse_events() -> None:
    asked = parse_opencode_sse_payload(
        json.dumps(
            {
                "type": "permission.asked",
                "data": {
                    "id": "perm_v2_1",
                    "sessionID": "ses_v2",
                    "action": "bash",
                    "resources": ["pytest -q"],
                    "message": "Execute pytest -q",
                },
            }
        )
    )
    assert asked == PermissionAskedEvent(
        permission_id="perm_v2_1",
        session_id="ses_v2",
        tool="bash",
        summary="Execute pytest -q",
    )

    started = parse_opencode_sse_payload(
        json.dumps({"type": "session.execution.started", "data": {"sessionID": "ses_v2"}})
    )
    assert started == StatusChangedEvent(status="running", message="Processing...", session_id="ses_v2")

    thinking = parse_opencode_sse_payload(
        json.dumps({"type": "session.reasoning.started", "data": {"sessionID": "ses_v2", "assistantMessageID": "m1", "ordinal": 0}})
    )
    assert thinking == StatusChangedEvent(status="running", message="Thinking...", session_id="ses_v2")

    tool = parse_opencode_sse_payload(
        json.dumps({"type": "session.tool.input.started", "data": {"sessionID": "ses_v2", "assistantMessageID": "m1", "id": "t1", "name": "bash"}})
    )
    assert tool == StatusChangedEvent(status="running", message="Running bash...", session_id="ses_v2")


def test_wp2apps_cli_transport_blocks_hardware_ble_without_explicit_opt_in() -> None:
    with pytest.raises(PermissionError):
        Wp2AppsCliTransport(
            mode="wp2apps_ble",
            sdk_dir=Path("../cmf-watch-sdk"),
            ble_address="AA:BB:CC:DD:EE:FF",
            allow_hardware_ble=False,
        )

    emu = Wp2AppsCliTransport(
        mode="wp2apps_emu",
        sdk_dir=Path("../cmf-watch-sdk"),
        hci_port=6400,
    )
    send_cmd = emu.build_send_command({"t": "status", "s": "idle", "m": "Ready"})
    assert "--hci-port" in send_cmd
    assert "6400" in send_cmd
    assert "--address" not in send_cmd
