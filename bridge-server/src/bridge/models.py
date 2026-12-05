"""Domain models and compact ABI 1.1 watch protocol serialization helpers."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

ABI_MSG_MAX_BYTES = 128

AgentStatusValue = Literal["idle", "running", "done", "error"]
PermissionDecision = Literal["approve", "reject"]


class PendingPermission(BaseModel):
    """Pending coding-agent tool permission request awaiting human approval."""

    permission_id: str
    session_id: str
    tool: str
    summary: str
    created_at: float = Field(default_factory=time.time)


class DraftPrompt(BaseModel):
    """Transcribed voice prompt awaiting user Send/Delete confirmation on the watch."""

    draft_id: str
    text: str


class PromptResult(BaseModel):
    """Captured assistant output for a user prompt (streamed live to Web UI & chunked to Watch)."""

    result_id: str
    prompt: str = ""
    text: str = ""
    session_id: str | None = None
    status: Literal["streaming", "done", "error"] = "streaming"
    created_at: float = 0.0
    created_at: float = Field(default_factory=time.time)


class HealthResponse(BaseModel):
    """Response model for GET /health."""

    bridge: Literal["ok"] = "ok"
    agent: Literal["ok", "unreachable"]
    sse_connected: bool
    watch_transport: str
    pending_permissions: int


class PromptRequest(BaseModel):
    """Request body for POST /api/v1/prompt."""

    prompt: str = Field(min_length=1)
    session_id: str | None = None


class PromptResponse(BaseModel):
    """Response body for POST /api/v1/prompt."""

    session_id: str
    status: Literal["queued"] = "queued"


class PermissionActionResponse(BaseModel):
    """Response body for approve/reject permission endpoints."""

    permission_id: str
    session_id: str
    decision: PermissionDecision
    response: Literal["once", "reject"]
    remember: Literal[False] = False


class AbortResponse(BaseModel):
    """Response body for session abort endpoint."""

    session_id: str
    status: Literal["aborted"] = "aborted"


class SimulateWatchActionRequest(BaseModel):
    """Debug payload for injecting watch->host messages into MockWatchTransport."""

    payload: dict[str, Any]


class WatchRespAction(BaseModel):
    """Parsed watch -> host approval/rejection response."""

    kind: Literal["resp"] = "resp"
    permission_id: str
    action: PermissionDecision


class WatchAbortAction(BaseModel):
    """Parsed watch -> host abort action."""

    kind: Literal["abort"] = "abort"


class WatchPingAction(BaseModel):
    """Parsed watch -> host sync ping."""

    kind: Literal["ping"] = "ping"


class WatchMicStartAction(BaseModel):
    """Watch started mic recording for a voice prompt."""

    kind: Literal["mic_start"] = "mic_start"


class WatchMicStopAction(BaseModel):
    """Watch stopped mic recording and requested STT transcription."""

    kind: Literal["mic_stop"] = "mic_stop"


class WatchMicCancelAction(BaseModel):
    """Watch canceled mic recording."""

    kind: Literal["mic_cancel"] = "mic_cancel"


class WatchAudioChunkAction(BaseModel):
    """Binary ADPCM audio chunk frame from the watch."""

    kind: Literal["_audio"] = "_audio"
    seq: int
    block: bytes


class WatchPromptSendAction(BaseModel):
    """User tapped Send on the watch Prompt Review View."""

    kind: Literal["prompt_send"] = "prompt_send"
    draft_id: str


class WatchPromptDelAction(BaseModel):
    """User tapped Delete on the watch Prompt Review View."""

    kind: Literal["prompt_del"] = "prompt_del"
    draft_id: str


WatchAction = (
    WatchRespAction
    | WatchAbortAction
    | WatchPingAction
    | WatchMicStartAction
    | WatchMicStopAction
    | WatchMicCancelAction
    | WatchAudioChunkAction
    | WatchPromptSendAction
    | WatchPromptDelAction
)


def truncate_text(text: str, max_chars: int) -> str:
    """Normalize whitespace and truncate text cleanly to <= max_chars characters."""
    cleaned = " ".join(text.split())
    if max_chars <= 0:
        return ""
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 3:
        return cleaned[:max_chars]
    return cleaned[: max_chars - 3].rstrip() + "..."


def encode_watch_message(payload: dict[str, Any]) -> bytes:
    """Serialize a watch protocol dict as compact UTF-8 JSON within ABI 1.1's 128-byte limit."""
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) > ABI_MSG_MAX_BYTES:
        raise ValueError(
            f"Watch message exceeds ABI 1.1 limit of {ABI_MSG_MAX_BYTES} bytes: {len(encoded)} bytes"
        )
    return encoded


def _fit_message_field(
    base_fields: dict[str, str],
    message_text: str,
    max_chars: int = 120,
) -> dict[str, str]:
    """Build a compact JSON payload whose `m` field is <= max_chars and total bytes <= 128."""
    msg = truncate_text(message_text, max_chars)
    payload = {**base_fields, "m": msg}
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) <= ABI_MSG_MAX_BYTES:
        return payload

    # Shrink `m` until total serialized UTF-8 JSON fits inside 128 bytes.
    lo, hi = 0, len(msg)
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = truncate_text(msg, mid)
        raw = json.dumps({**base_fields, "m": candidate}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(raw) <= ABI_MSG_MAX_BYTES:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    result = {**base_fields, "m": best}
    # Verify final payload fits (in extreme cases with very long id/tool, trim tool too).
    if len(json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) > ABI_MSG_MAX_BYTES:
        if "tool" in result:
            result["tool"] = truncate_text(result["tool"], 16)
        if len(json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) > ABI_MSG_MAX_BYTES:
            result["m"] = ""
    return result


def build_status_payload(
    status: AgentStatusValue,
    message: str,
    max_chars: int = 120,
) -> dict[str, str]:
    """Construct compact host -> watch `status` payload."""
    return _fit_message_field({"t": "status", "s": status}, message, max_chars=max_chars)


def build_perm_payload(
    permission_id: str,
    tool: str,
    summary: str,
    max_chars: int = 120,
) -> dict[str, str]:
    """Construct compact host -> watch `perm` payload (summary <= max_chars, frame <= 128 B)."""
    clean_tool = truncate_text(tool or "tool", 24) or "tool"
    return _fit_message_field(
        {"t": "perm", "id": permission_id, "tool": clean_tool},
        summary,
        max_chars=max_chars,
    )


def build_clear_payload(permission_id: str) -> dict[str, str]:
    """Construct compact host -> watch `clear` payload."""
    payload = {"t": "clear", "id": permission_id}
    encode_watch_message(payload)
    return payload


def build_draft_payload(
    draft_id: str,
    text: str,
    max_chars: int = 120,
) -> dict[str, str]:
    """Construct compact host -> watch `draft` payload for voice prompt confirmation."""
    return _fit_message_field({"t": "draft", "id": draft_id}, text, max_chars=max_chars)


def build_draft_clear_payload(draft_id: str) -> dict[str, str]:
    """Construct compact host -> watch `draft_clear` payload."""
    payload = {"t": "draft_clear", "id": draft_id}
    encode_watch_message(payload)
    return payload


_MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]+\)")
_MD_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\s*")
_MD_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
_MD_QUOTE_RE = re.compile(r"(?m)^\s*>\s?")
_MD_BULLET_RE = re.compile(r"(?m)^\s*[-*•]\s+")
_MD_EMPH_RE = re.compile(r"(\*\*|__|\*|_|~~|`)")


def strip_markdown_to_plain_text(text: str) -> str:
    """Convert Markdown-formatted agent output into clean, readable plain text."""
    s = _MD_CODE_FENCE_RE.sub("", text)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _MD_HEADING_RE.sub("", s)
    s = _MD_QUOTE_RE.sub("", s)
    s = _MD_BULLET_RE.sub("", s)
    s = _MD_EMPH_RE.sub("", s)
    return " ".join(s.strip().split())


def build_result_payloads(
    text: str,
    max_chunks: int = 5,
    max_total_chars: int = 480,
) -> list[dict[str, Any]]:
    """Split an OpenCode plain-text prompt result into ABI 1.1 <= 128 B `res` frames for the watch.

    Each frame uses compact JSON `{"t":"res","i":<idx>,"n":<total>,"m":"<chunk>"}`.
    """
    collapsed = strip_markdown_to_plain_text(text)
    if not collapsed:
        return []
    clipped = truncate_text(collapsed, max_total_chars)
    raw_chunks: list[str] = []
    rest = clipped
    while rest and len(raw_chunks) < max_chunks:
        # Binary-search the longest prefix of `rest` that fits inside 128 B with worst-case overhead.
        lo, hi = 1, len(rest)
        best = 1
        while lo <= hi:
            mid = (lo + hi) // 2
            candidate = rest[:mid]
            probe = {"t": "res", "i": len(raw_chunks), "n": max_chunks, "m": candidate}
            encoded = json.dumps(probe, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if len(encoded) <= ABI_MSG_MAX_BYTES:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        # Prefer splitting on a space boundary if there's more text remaining.
        split_at = best
        if best < len(rest):
            sp = rest.rfind(" ", 0, best)
            if sp > best // 2:
                split_at = sp + 1
        piece = rest[:split_at]
        raw_chunks.append(piece)
        rest = rest[split_at:]

    total = len(raw_chunks)
    frames: list[dict[str, Any]] = []
    for idx, piece in enumerate(raw_chunks):
        frame: dict[str, Any] = {"t": "res", "i": idx, "n": total, "m": piece}
        encode_watch_message(frame)
        frames.append(frame)
    return frames


def parse_watch_action(payload: dict[str, Any]) -> WatchAction | None:
    """Parse an incoming watch -> host JSON/binary dict into a strongly typed action."""
    if not isinstance(payload, dict):
        return None
    msg_type = payload.get("t")
    if msg_type == "resp":
        perm_id = payload.get("id")
        action = payload.get("a")
        if isinstance(perm_id, str) and perm_id and action in ("approve", "reject"):
            return WatchRespAction(permission_id=perm_id, action=action)
        return None
    if msg_type == "abort":
        return WatchAbortAction()
    if msg_type == "ping":
        return WatchPingAction()
    if msg_type == "mic_start":
        return WatchMicStartAction()
    if msg_type == "mic_stop":
        return WatchMicStopAction()
    if msg_type == "mic_cancel":
        return WatchMicCancelAction()
    if msg_type == "_audio":
        hex_data = payload.get("data")
        if isinstance(hex_data, str):
            try:
                raw = bytes.fromhex(hex_data)
            except ValueError:
                return None
            if len(raw) >= 5 and raw[0] == ord("A"):
                return WatchAudioChunkAction(seq=raw[1], block=raw[2:])
        return None
    if msg_type == "prompt_send":
        draft_id = payload.get("id")
        if isinstance(draft_id, str) and draft_id:
            return WatchPromptSendAction(draft_id=draft_id)
        return None
    if msg_type == "prompt_del":
        draft_id = payload.get("id")
        if isinstance(draft_id, str) and draft_id:
            return WatchPromptDelAction(draft_id=draft_id)
        return None
    return None
