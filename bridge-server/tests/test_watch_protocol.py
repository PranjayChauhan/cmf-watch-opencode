"""Unit tests for compact watch <-> bridge JSON protocol and wp2apps listen parser."""

from __future__ import annotations

import json

import pytest

from bridge.models import (
    ABI_MSG_MAX_BYTES,
    WatchAbortAction,
    WatchPingAction,
    WatchRespAction,
    build_clear_payload,
    build_perm_payload,
    build_status_payload,
    encode_watch_message,
    parse_watch_action,
)
from bridge.watch_transport.wp2apps_cli import parse_wp2apps_listen_line


def test_status_perm_and_clear_payloads_fit_abi_1_1_128_byte_budget() -> None:
    status = build_status_payload("running", "Executing a very long status description " * 5)
    assert status["t"] == "status"
    assert status["s"] == "running"
    assert len(status["m"]) <= 120
    assert len(encode_watch_message(status)) <= ABI_MSG_MAX_BYTES

    perm = build_perm_payload(
        permission_id="perm_1234567890",
        tool="bash",
        summary="Run pytest tests/ --maxfail=1 --disable-warnings " * 4,
    )
    assert perm["t"] == "perm"
    assert perm["id"] == "perm_1234567890"
    assert perm["tool"] == "bash"
    assert len(perm["m"]) <= 120
    assert len(encode_watch_message(perm)) <= ABI_MSG_MAX_BYTES

    # Multibyte UTF-8 summary still stays <= 128 UTF-8 bytes
    utf8_perm = build_perm_payload(
        permission_id="perm_utf8",
        tool="edit",
        summary="Привет мир — длинная строка проверки бюджета байтов " * 3,
    )
    assert len(encode_watch_message(utf8_perm)) <= ABI_MSG_MAX_BYTES

    clear = build_clear_payload("perm_123")
    assert clear == {"t": "clear", "id": "perm_123"}
    assert len(encode_watch_message(clear)) <= ABI_MSG_MAX_BYTES


def test_encode_watch_message_rejects_oversized_raw_payload() -> None:
    with pytest.raises(ValueError, match="128"):
        encode_watch_message({"t": "status", "s": "idle", "m": "x" * 200})


def test_parse_watch_action_variants() -> None:
    assert parse_watch_action({"t": "resp", "id": "perm_1", "a": "approve"}) == WatchRespAction(
        permission_id="perm_1",
        action="approve",
    )
    assert parse_watch_action({"t": "resp", "id": "perm_1", "a": "reject"}) == WatchRespAction(
        permission_id="perm_1",
        action="reject",
    )
    assert parse_watch_action({"t": "abort"}) == WatchAbortAction()
    assert parse_watch_action({"t": "ping"}) == WatchPingAction()
    # Invalid / malformed actions safely return None
    assert parse_watch_action({"t": "resp", "id": "perm_1", "a": "always"}) is None
    assert parse_watch_action({"t": "unknown"}) is None


def test_parse_wp2apps_listen_line() -> None:
    # Initial status line from wp2apps listen is ignored
    assert parse_wp2apps_listen_line('{"running": "0", "abi_1_1": true, "paused": false}') is None

    # Valid message line with text field
    text = '{"t":"resp","id":"perm_1","a":"approve"}'
    line = json.dumps({"seq": 1, "slot": 0, "data": text.encode().hex(), "text": text})
    assert parse_wp2apps_listen_line(line) == {"t": "resp", "id": "perm_1", "a": "approve"}

    # Valid message line with hex-only fallback
    ping_hex = b'{"t":"ping"}'.hex()
    assert parse_wp2apps_listen_line(json.dumps({"seq": 2, "slot": 0, "data": ping_hex, "text": None})) == {
        "t": "ping"
    }

    # Garbage line safely ignored
    assert parse_wp2apps_listen_line("not-json") is None
