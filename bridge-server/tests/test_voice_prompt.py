"""Tests for watch voice recording -> ADPCM decode -> STT -> Draft Review (Send / Delete)."""

from __future__ import annotations

import json
import struct
from collections.abc import AsyncIterator

import pytest

from bridge.agents.base import AgentEvent, CodingAgentAdapter
from bridge.config import BridgeSettings
from bridge.main import create_app
from bridge.models import ABI_MSG_MAX_BYTES, encode_watch_message
from bridge.sse_watcher import BridgeCoordinator
from bridge.stt import adpcm_blocks_to_float32_16k, decode_adpcm_block
from bridge.watch_transport.mock import MockWatchTransport
from bridge.watch_transport.wp2apps_cli import parse_wp2apps_listen_line


class FakeTranscriber:
    def __init__(self, result: str) -> None:
        self.result = result
        self.received_blocks: list[bytes] = []

    async def transcribe_adpcm(self, blocks: list[bytes]) -> str:
        self.received_blocks = list(blocks)
        return self.result


class RecordingAgent(CodingAgentAdapter):
    def __init__(self) -> None:
        self.submitted: list[tuple[str, str]] = []

    async def health(self) -> bool:
        return True

    async def get_active_session_id(self) -> str | None:
        return "ses_voice"

    async def create_session(self) -> str:
        return "ses_voice"

    async def submit_prompt(self, session_id: str, prompt: str) -> None:
        self.submitted.append((session_id, prompt))

    async def respond_permission(self, session_id: str, permission_id: str, approve: bool) -> None:
        return None

    async def abort_session(self, session_id: str) -> None:
        return None

    async def stream_events(self) -> AsyncIterator[AgentEvent]:
        if False:
            yield  # type: ignore[misc]


def test_adpcm_decoder_matches_cmf_watch_sdk_vectors() -> None:
    # Exact test vector from cmf-watch-sdk/sdk/cmf-wp2-app/src/adpcm.rs (decodes_the_shared_vector)
    blk = bytes([
        0x00, 0x00, 0x00, 0x70, 0x77, 0x77, 0x77, 0x77, 0x80, 0x98,
        0x98, 0x9A, 0xBA, 0xBA, 0xBA, 0xAA, 0x89, 0x10, 0x42,
    ])
    pcm = decode_adpcm_block(blk)
    assert pcm[:10] == [0, 11, 41, 104, 240, 533, 1164, 2521, 5431, 11667]
    audio_16k = adpcm_blocks_to_float32_16k([blk])
    assert audio_16k.shape == (64,)


def test_parse_wp2apps_listen_line_handles_binary_audio_chunk() -> None:
    raw_frame = b"A\x05" + struct.pack("<hB", 100, 3) + b"\x12\x34\x56\x78"
    line = json.dumps({"seq": 7, "slot": 0, "data": raw_frame.hex(), "text": None})
    parsed = parse_wp2apps_listen_line(line)
    assert parsed == {"t": "_audio", "data": raw_frame.hex()}


@pytest.mark.asyncio
async def test_voice_prompt_mic_to_send_and_delete_roundtrip() -> None:
    agent = RecordingAgent()
    transport = MockWatchTransport()
    stt = FakeTranscriber("Run pytest on the bridge server and report any failures cleanly")
    app = create_app(
        settings=BridgeSettings(bridge_api_key="k", watch_transport="mock"),
        agent=agent,
        transport=transport,
        transcriber=stt,
        start_background_tasks=False,
    )
    coord: BridgeCoordinator = app.state.coordinator

    # 1. Start mic, push 2 ADPCM chunks, stop mic -> draft payload pushed to watch
    assert await coord.handle_watch_message({"t": "mic_start"})
    blk = struct.pack("<hB", 0, 0) + b"\x11" * 20
    frame1 = b"A\x00" + blk
    frame2 = b"A\x01" + blk
    assert await coord.handle_watch_message({"t": "_audio", "data": frame1.hex()})
    assert await coord.handle_watch_message({"t": "_audio", "data": frame2.hex()})
    assert await coord.handle_watch_message({"t": "mic_stop"})

    assert stt.received_blocks == [blk, blk]
    draft_msg = transport.sent_messages[-1]
    assert draft_msg["t"] == "draft"
    draft_id = draft_msg["id"]
    assert len(encode_watch_message(draft_msg)) <= ABI_MSG_MAX_BYTES

    # 2. User taps Send -> full transcribed text submitted to OpenCode + draft_clear sent
    assert await coord.handle_watch_message({"t": "prompt_send", "id": draft_id})
    assert agent.submitted == [
        ("ses_voice", "Run pytest on the bridge server and report any failures cleanly")
    ]
    assert {"t": "draft_clear", "id": draft_id} in transport.sent_messages

    # 3. Record another prompt and tap Delete -> discarded, NOT sent to OpenCode
    assert await coord.handle_watch_message({"t": "mic_start"})
    assert await coord.handle_watch_message({"t": "_audio", "data": frame1.hex()})
    assert await coord.handle_watch_message({"t": "mic_stop"})
    draft_id_2 = transport.sent_messages[-1]["id"]
    assert await coord.handle_watch_message({"t": "prompt_del", "id": draft_id_2})
    assert len(agent.submitted) == 1
    assert {"t": "draft_clear", "id": draft_id_2} in transport.sent_messages
