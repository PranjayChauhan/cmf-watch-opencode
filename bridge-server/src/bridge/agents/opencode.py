"""OpenCode headless HTTP/SSE adapter supporting both v1 (spec) and v2 (/api/*) routes."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any, Literal

import httpx

from bridge.agents.base import (
    AgentEvent,
    CodingAgentAdapter,
    PermissionAskedEvent,
    PermissionClearedEvent,
    ResultReadyEvent,
    StatusChangedEvent,
    TextDeltaEvent,
)

logger = logging.getLogger(__name__)


def _extract_summary(data: dict[str, Any]) -> str:
    """Extract a concise human-readable summary from an OpenCode permission payload."""
    for key in ("title", "message", "summary", "description"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()

    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        for key in ("command", "cmd", "path", "file", "filePath", "pattern", "description"):
            val = metadata.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

    for key in ("pattern", "patterns", "resources"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list):
            joined = ", ".join(str(x) for x in val if x)
            if joined:
                return joined

    tool = data.get("type") or data.get("tool") or data.get("permission") or data.get("action") or "action"
    return f"Allow {tool}?"


def _extract_tool(data: dict[str, Any]) -> str:
    """Extract tool/action name from an OpenCode permission payload."""
    for key in ("tool", "permission", "action", "type", "name"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            # Avoid returning SSE event names if top-level payload was passed
            if not val.startswith("permission."):
                return val.strip()
    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        for key in ("tool", "name"):
            val = metadata.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return "tool"


def parse_opencode_sse_payload(raw_data: str, event_name: str | None = None) -> AgentEvent | None:
    """Parse a single OpenCode SSE JSON frame (v1 or v2) into a normalized AgentEvent."""
    raw_data = raw_data.strip()
    if not raw_data:
        return None
    try:
        envelope = json.loads(raw_data)
    except json.JSONDecodeError:
        logger.debug("Ignoring non-JSON SSE data: %r", raw_data[:80])
        return None

    if not isinstance(envelope, dict):
        return None

    # Handle GlobalEvent wrapper {"directory": ..., "payload": {"type": ..., "properties": ...}}
    if "payload" in envelope and isinstance(envelope["payload"], dict):
        envelope = envelope["payload"]

    ev_type = envelope.get("type") or event_name or ""
    if not isinstance(ev_type, str):
        return None

    # OpenCode v1 uses `properties`, OpenCode v2 uses `data`
    props = envelope.get("properties")
    if not isinstance(props, dict):
        props = envelope.get("data")
    if not isinstance(props, dict):
        props = envelope

    # 1. Permission requested
    if ev_type in ("permission.updated", "permission.asked"):
        perm_id = props.get("id") or props.get("permissionID") or props.get("requestID")
        session_id = props.get("sessionID") or props.get("session_id") or ""
        if isinstance(perm_id, str) and perm_id:
            return PermissionAskedEvent(
                permission_id=perm_id,
                session_id=str(session_id),
                tool=_extract_tool(props),
                summary=_extract_summary(props),
            )
        return None

    # 2. Permission resolved elsewhere
    if ev_type in ("permission.replied", "permission.resolved"):
        perm_id = props.get("requestID") or props.get("permissionID") or props.get("id")
        session_id = props.get("sessionID") or props.get("session_id")
        if isinstance(perm_id, str) and perm_id:
            return PermissionClearedEvent(
                permission_id=perm_id,
                session_id=str(session_id) if session_id else None,
            )
        return None

    # 3. Session status updates (v1 & v2)
    session_id = props.get("sessionID") or props.get("session_id")
    sid_str = str(session_id) if session_id else None

    if ev_type == "session.status":
        status_obj = props.get("status")
        raw_status = status_obj.get("type") if isinstance(status_obj, dict) else status_obj
        if raw_status in ("busy", "running"):
            return StatusChangedEvent(status="running", message="Processing...", session_id=sid_str)
        if raw_status == "retry":
            return StatusChangedEvent(status="running", message="Retrying...", session_id=sid_str)
        if raw_status == "idle":
            return StatusChangedEvent(status="idle", message="Ready", session_id=sid_str)
        if raw_status == "error":
            return StatusChangedEvent(status="error", message="Agent error", session_id=sid_str)
        return None

    if ev_type in ("session.idle", "session.execution.succeeded"):
        return StatusChangedEvent(status="done", message="Done", session_id=sid_str)

    if ev_type in ("session.execution.started", "session.step.started"):
        return StatusChangedEvent(status="running", message="Processing...", session_id=sid_str)

    if ev_type == "session.reasoning.started":
        return StatusChangedEvent(status="running", message="Thinking...", session_id=sid_str)

    if ev_type == "session.text.started":
        return StatusChangedEvent(status="running", message="Responding...", session_id=sid_str)

    if ev_type == "session.text.delta":
        delta = props.get("delta")
        if isinstance(delta, str) and delta:
            msg_id = props.get("assistantMessageID") or props.get("messageID")
            return TextDeltaEvent(
                delta=delta,
                session_id=sid_str,
                message_id=str(msg_id) if msg_id else None,
            )
        return None

    if ev_type == "session.text.ended":
        text = props.get("text")
        if isinstance(text, str) and text.strip():
            msg_id = props.get("assistantMessageID") or props.get("messageID")
            return ResultReadyEvent(
                text=text.strip(),
                session_id=sid_str,
                message_id=str(msg_id) if msg_id else None,
            )
        return None

    if ev_type == "message.part.updated":
        part = props.get("part")
        if isinstance(part, dict) and part.get("type") == "text":
            delta = props.get("delta")
            if isinstance(delta, str) and delta:
                msg_id = part.get("messageID") or props.get("messageID")
                return TextDeltaEvent(
                    delta=delta,
                    session_id=sid_str,
                    message_id=str(msg_id) if msg_id else None,
                )
            text = part.get("text")
            if isinstance(text, str) and text.strip():
                msg_id = part.get("messageID") or props.get("messageID")
                return ResultReadyEvent(
                    text=text.strip(),
                    session_id=sid_str,
                    message_id=str(msg_id) if msg_id else None,
                )
        return None

    if ev_type == "session.tool.input.started":
        tool_name = props.get("name")
        msg = f"Running {tool_name}..." if isinstance(tool_name, str) and tool_name.strip() else "Running tool..."
        return StatusChangedEvent(status="running", message=msg, session_id=sid_str)

    if ev_type == "session.tool.called":
        return StatusChangedEvent(status="running", message="Executing tool...", session_id=sid_str)

    if ev_type == "session.shell.started":
        return StatusChangedEvent(status="running", message="Running shell...", session_id=sid_str)

    if ev_type == "session.compaction.started":
        return StatusChangedEvent(status="running", message="Compacting...", session_id=sid_str)

    if ev_type == "session.retry.scheduled":
        return StatusChangedEvent(status="running", message="Retrying...", session_id=sid_str)

    if ev_type == "session.execution.interrupted":
        return StatusChangedEvent(status="idle", message="Aborted", session_id=sid_str)

    if ev_type in ("session.error", "session.execution.failed"):
        err = props.get("error")
        err_msg = "Agent error"
        if isinstance(err, dict):
            msg = err.get("message") or err.get("name")
            if isinstance(msg, str) and msg.strip():
                err_msg = msg.strip()
        elif isinstance(err, str) and err.strip():
            err_msg = err.strip()
        return StatusChangedEvent(status="error", message=err_msg, session_id=sid_str)

    return None


class OpenCodeAdapter(CodingAgentAdapter):
    """HTTP + SSE adapter for `opencode serve --port 4096`."""

    def __init__(
        self,
        base_url: str,
        username: str = "opencode",
        password: str = "",
        timeout_sec: float = 30.0,
        api_mode: Literal["v1", "v2", "auto"] = "v1",
        provider_id: str = "",
        model_id: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_mode = api_mode
        self.provider_id = provider_id.strip()
        self.model_id = model_id.strip()
        self._configured_sessions: set[str] = set()
        self._resolved_mode: Literal["v1", "v2"] = "v2" if api_mode == "v2" else "v1"
        self._owns_client = client is None
        auth = httpx.BasicAuth(username, password) if password else None
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            auth=auth,
            timeout=httpx.Timeout(timeout_sec, read=None),
        )

    async def _detect_mode_if_auto(self) -> Literal["v1", "v2"]:
        if self.api_mode in ("v1", "v2"):
            self._resolved_mode = self.api_mode
            return self._resolved_mode

        # Probe OpenAPI JSON to distinguish v2 (/api/*) from v1
        try:
            resp = await self._client.get("/openapi.json", timeout=5.0)
            if resp.status_code == 200 and "application/json" in resp.headers.get("content-type", ""):
                doc = resp.json()
                paths = doc.get("paths", {})
                if "/api/event" in paths or "/api/info" in paths:
                    self._resolved_mode = "v2"
                    return self._resolved_mode
        except Exception:
            pass
        self._resolved_mode = "v1"
        return self._resolved_mode

    async def inspect_openapi(self) -> dict[str, Any] | None:
        """Inspect /doc (v1) or /openapi.json (v2) to verify live OpenCode routes."""
        for path in ("/doc", "/openapi.json"):
            try:
                resp = await self._client.get(path, timeout=5.0)
                if resp.status_code == 200 and "application/json" in resp.headers.get("content-type", ""):
                    data = resp.json()
                    if isinstance(data, dict) and "paths" in data:
                        if self.api_mode == "auto":
                            paths = data.get("paths", {})
                            self._resolved_mode = "v2" if ("/api/event" in paths or "/api/info" in paths) else "v1"
                        return data
            except Exception as exc:
                logger.debug("OpenAPI check failed on %s: %s", path, exc)
        return None

    async def health(self) -> bool:
        mode = await self._detect_mode_if_auto()
        path = "/api/info" if mode == "v2" else "/global/health"
        try:
            resp = await self._client.get(path, timeout=5.0)
            if resp.status_code != 200:
                return False
            ct = resp.headers.get("content-type", "")
            if "text/html" in ct:
                return False
            return True
        except httpx.HTTPError:
            return False

    async def get_active_session_id(self) -> str | None:
        mode = await self._detect_mode_if_auto()
        path = "/api/session/active" if mode == "v2" else "/session/status"
        resp = await self._client.get(path, timeout=10.0)
        resp.raise_for_status()
        payload = resp.json()

        # v2 wraps in {"data": {"ses_...": {...}}}
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = payload["data"]

        if isinstance(payload, dict):
            # Prefer a busy/running session, otherwise take the first session key
            first_sid: str | None = None
            for sid, info in payload.items():
                if not isinstance(sid, str):
                    continue
                if first_sid is None:
                    first_sid = sid
                if isinstance(info, dict):
                    st = info.get("type") or info.get("status")
                    if st in ("busy", "running", "active"):
                        return sid
            return first_sid
        return None

    async def _ensure_session_model(self, session_id: str, mode: Literal["v1", "v2"]) -> None:
        if mode != "v2" or not (self.provider_id and self.model_id) or session_id in self._configured_sessions:
            return
        try:
            resp = await self._client.post(
                f"/api/session/{session_id}/model",
                json={"model": {"providerID": self.provider_id, "id": self.model_id}},
                timeout=10.0,
            )
            if resp.status_code < 400:
                self._configured_sessions.add(session_id)
        except Exception as exc:
            logger.warning("Could not set OpenCode model %s/%s: %s", self.provider_id, self.model_id, exc)

    async def create_session(self) -> str:
        mode = await self._detect_mode_if_auto()
        path = "/api/session" if mode == "v2" else "/session"
        resp = await self._client.post(path, json={}, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict):
            if isinstance(data.get("data"), dict):
                data = data["data"]
            sid = data.get("id") or data.get("sessionID")
            if isinstance(sid, str) and sid:
                await self._ensure_session_model(sid, mode)
                return sid
        raise RuntimeError(f"OpenCode create_session returned unexpected payload: {data!r}")

    async def submit_prompt(self, session_id: str, prompt: str) -> None:
        mode = await self._detect_mode_if_auto()
        await self._ensure_session_model(session_id, mode)
        if mode == "v2":
            path = f"/api/session/{session_id}/prompt"
            body: dict[str, Any] = {"text": prompt}
        else:
            path = f"/session/{session_id}/prompt_async"
            body = {"parts": [{"type": "text", "text": prompt}]}
        resp = await self._client.post(path, json=body, timeout=15.0)
        resp.raise_for_status()

    async def respond_permission(
        self,
        session_id: str,
        permission_id: str,
        approve: bool,
    ) -> None:
        """Resolve permission strictly as one-shot ('once') or 'reject' — NEVER remember/always."""
        mode = await self._detect_mode_if_auto()
        decision = "once" if approve else "reject"
        if mode == "v2":
            path = f"/api/session/{session_id}/permission/{permission_id}/reply"
            body: dict[str, Any] = {"decision": decision}
        else:
            path = f"/session/{session_id}/permissions/{permission_id}"
            body = {"response": decision, "remember": False}
        resp = await self._client.post(path, json=body, timeout=10.0)
        resp.raise_for_status()

    async def abort_session(self, session_id: str) -> None:
        mode = await self._detect_mode_if_auto()
        path = f"/api/session/{session_id}/interrupt" if mode == "v2" else f"/session/{session_id}/abort"
        resp = await self._client.post(path, json={}, timeout=10.0)
        resp.raise_for_status()

    async def stream_events(self) -> AsyncIterator[AgentEvent]:
        mode = await self._detect_mode_if_auto()
        path = "/api/event" if mode == "v2" else "/event"
        headers = {"Accept": "text/event-stream"}
        async with self._client.stream("GET", path, headers=headers) as response:
            response.raise_for_status()
            event_name: str | None = None
            data_lines: list[str] = []

            async for line in response.aiter_lines():
                if line == "":
                    if data_lines:
                        raw = "\n".join(data_lines)
                        parsed = parse_opencode_sse_payload(raw, event_name=event_name)
                        if parsed is not None:
                            yield parsed
                    event_name = None
                    data_lines = []
                elif line.startswith(":"):
                    continue
                elif line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())

            # Flush trailing event if stream ended without final blank line
            if data_lines:
                parsed = parse_opencode_sse_payload("\n".join(data_lines), event_name=event_name)
                if parsed is not None:
                    yield parsed

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
