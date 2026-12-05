"""Tests for OpenCode text result streaming, chunked watch result payloads, and Companion UI API."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from bridge.agents.base import (
    AgentEvent,
    CodingAgentAdapter,
    ResultReadyEvent,
    StatusChangedEvent,
    TextDeltaEvent,
)
from bridge.agents.opencode import parse_opencode_sse_payload
from bridge.config import BridgeSettings
from bridge.main import create_app
from bridge.models import ABI_MSG_MAX_BYTES, build_result_payloads, encode_watch_message
from bridge.watch_transport.mock import MockWatchTransport


class _FakeResultAgent(CodingAgentAdapter):
    def __init__(self) -> None:
        self.submitted: list[tuple[str, str]] = []

    async def health(self) -> bool:
        return True

    async def get_active_session_id(self) -> str | None:
        return "ses_ui_1"

    async def create_session(self) -> str:
        return "ses_ui_1"

    async def submit_prompt(self, session_id: str, prompt: str) -> None:
        self.submitted.append((session_id, prompt))

    async def respond_permission(self, session_id: str, permission_id: str, approve: bool) -> None:
        return None

    async def abort_session(self, session_id: str) -> None:
        return None

    async def stream_events(self):
        if False:
            yield StatusChangedEvent(status="idle", message="Ready")


def test_parse_opencode_v2_text_delta_and_ended_events() -> None:
    ev_delta = parse_opencode_sse_payload(
        '{"type":"session.text.delta","data":{"sessionID":"ses_1","assistantMessageID":"msg_1","ordinal":0,"delta":"Hello "}}'
    )
    assert isinstance(ev_delta, TextDeltaEvent)
    assert ev_delta.delta == "Hello "
    assert ev_delta.session_id == "ses_1"

    ev_ended = parse_opencode_sse_payload(
        '{"type":"session.text.ended","data":{"sessionID":"ses_1","assistantMessageID":"msg_1","ordinal":0,"text":"Hello world from OpenCode!"}}'
    )
    assert isinstance(ev_ended, ResultReadyEvent)
    assert ev_ended.text == "Hello world from OpenCode!"
    assert ev_ended.session_id == "ses_1"


def test_build_result_payloads_chunks_within_128_byte_abi_limit() -> None:
    long_text = (
        "### Summary\n"
        "- **OpenCode** refactored the `auth` module and [docs](https://example.com), "
        "added unit tests for token rotation, and verified all 24 test cases pass with zero regressions.\n"
        "- Next step: deploy to staging and monitor latency metrics."
    )
    frames = build_result_payloads(long_text)
    assert len(frames) >= 2
    assert all(f["t"] == "res" and f["n"] == len(frames) for f in frames)
    for idx, frame in enumerate(frames):
        assert frame["i"] == idx
        raw = encode_watch_message(frame)
        assert len(raw) <= ABI_MSG_MAX_BYTES
    reassembled = "".join(f["m"] for f in frames)
    assert "**" not in reassembled
    assert "`" not in reassembled
    assert "###" not in reassembled
    assert "https://example.com" not in reassembled
    assert "Summary OpenCode refactored the auth module and docs" in reassembled


@pytest.mark.asyncio
async def test_result_streaming_to_watch_and_companion_ui_state() -> None:
    agent = _FakeResultAgent()
    transport = MockWatchTransport()
    app = create_app(
        settings=BridgeSettings(bridge_api_key="test-key", watch_transport="mock"),
        agent=agent,
        transport=transport,
        start_background_tasks=False,
    )
    coordinator = app.state.coordinator

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/ui/prompt", json={"prompt": "Summarize status"})
        assert resp.status_code == 200
        assert agent.submitted == [("ses_ui_1", "Summarize status")]

        await coordinator.handle_agent_event(TextDeltaEvent(delta="All checks ", session_id="ses_ui_1"))
        await coordinator.handle_agent_event(TextDeltaEvent(delta="passed cleanly.", session_id="ses_ui_1"))
        await coordinator.handle_agent_event(
            ResultReadyEvent(text="All checks passed cleanly.", session_id="ses_ui_1")
        )
        await coordinator.handle_agent_event(
            StatusChangedEvent(status="done", message="Done", session_id="ses_ui_1")
        )

        # Watch received chunked `res` frame(s)
        res_frames = [m for m in transport.sent_messages if m.get("t") == "res"]
        assert len(res_frames) == 1
        assert res_frames[0]["m"] == "All checks passed cleanly."

        state_resp = await client.get("/api/ui/state")
        assert state_resp.status_code == 200
        data = state_resp.json()
        assert data["latest_result"]["text"] == "All checks passed cleanly."
        assert data["latest_result"]["prompt"] == "Summarize status"
        assert len(data["history"]) == 1
