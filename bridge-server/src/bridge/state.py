"""In-memory bridge state tracking active session, status, and pending permissions."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Any

from bridge.models import AgentStatusValue, DraftPrompt, PendingPermission, PromptResult

_MAX_AUDIO_BYTES = 160 * 1024  # ~40 seconds of 8 kHz IMA ADPCM at 4 KB/s
_MAX_RESULT_HISTORY = 25


class BridgeState:
    """Thread-safe / asyncio-safe in-memory state for the bridge server."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.agent_status: AgentStatusValue = "idle"
        self.status_message: str = "Ready"
        self.active_session_id: str | None = None
        self.sse_connected: bool = False
        self._pending: OrderedDict[str, PendingPermission] = OrderedDict()
        self._recording: bool = False
        self._audio_chunks: list[bytes] = []
        self._audio_bytes: int = 0
        self._draft_prompt: DraftPrompt | None = None
        self._draft_counter: int = 0
        self._result_counter: int = 0
        self._streaming_result: PromptResult | None = None
        self._latest_result: PromptResult | None = None
        self._results_history: list[PromptResult] = []
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """Register a real-time SSE subscriber for the React Companion UI."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        msg = {"type": event_type, "data": data}
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    async def set_sse_connected(self, connected: bool) -> None:
        async with self._lock:
            self.sse_connected = connected
            self._broadcast("sse", {"sse_connected": connected})

    async def set_active_session(self, session_id: str | None) -> None:
        async with self._lock:
            if session_id:
                self.active_session_id = session_id

    async def set_status(
        self,
        status: AgentStatusValue,
        message: str,
        session_id: str | None = None,
    ) -> None:
        async with self._lock:
            self.agent_status = status
            self.status_message = message
            if session_id:
                self.active_session_id = session_id
            self._broadcast(
                "status",
                {
                    "status": self.agent_status,
                    "message": self.status_message,
                    "session_id": self.active_session_id,
                },
            )

    async def add_permission(self, permission: PendingPermission) -> None:
        async with self._lock:
            self._pending[permission.permission_id] = permission
            if permission.session_id:
                self.active_session_id = permission.session_id
            self._broadcast("permission", {"pending": [p.model_dump() for p in self._pending.values()]})

    async def get_permission(self, permission_id: str) -> PendingPermission | None:
        async with self._lock:
            return self._pending.get(permission_id)

    async def remove_permission(self, permission_id: str) -> PendingPermission | None:
        async with self._lock:
            removed = self._pending.pop(permission_id, None)
            self._broadcast("permission", {"pending": [p.model_dump() for p in self._pending.values()]})
            return removed

    async def oldest_permission(self) -> PendingPermission | None:
        async with self._lock:
            if not self._pending:
                return None
            return next(iter(self._pending.values()))

    async def list_permissions(self) -> list[PendingPermission]:
        async with self._lock:
            return list(self._pending.values())

    async def snapshot_status(self) -> tuple[AgentStatusValue, str, str | None]:
        async with self._lock:
            return self.agent_status, self.status_message, self.active_session_id

    async def start_recording(self) -> None:
        async with self._lock:
            self._recording = True
            self._audio_chunks.clear()
            self._audio_bytes = 0
            self._broadcast("recording", {"recording": True})

    async def append_audio_chunk(self, block: bytes) -> bool:
        async with self._lock:
            if not self._recording:
                return False
            if self._audio_bytes + len(block) > _MAX_AUDIO_BYTES:
                return False
            self._audio_chunks.append(block)
            self._audio_bytes += len(block)
            return True

    async def cancel_recording(self) -> None:
        async with self._lock:
            self._recording = False
            self._audio_chunks.clear()
            self._audio_bytes = 0
            self._broadcast("recording", {"recording": False})

    async def finish_recording(self) -> list[bytes]:
        async with self._lock:
            self._recording = False
            chunks = list(self._audio_chunks)
            self._audio_chunks.clear()
            self._audio_bytes = 0
            self._broadcast("recording", {"recording": False})
            return chunks

    async def set_draft_prompt(self, text: str) -> DraftPrompt:
        async with self._lock:
            self._draft_counter += 1
            draft = DraftPrompt(draft_id=f"d_{self._draft_counter}", text=text)
            self._draft_prompt = draft
            self._broadcast("draft", {"draft": draft.model_dump()})
            return draft

    async def get_draft_prompt(self) -> DraftPrompt | None:
        async with self._lock:
            return self._draft_prompt

    async def pop_draft_prompt(self, draft_id: str | None = None) -> DraftPrompt | None:
        async with self._lock:
            cur = self._draft_prompt
            if cur is None:
                return None
            if draft_id is None or cur.draft_id == draft_id:
                self._draft_prompt = None
                self._broadcast("draft", {"draft": None})
                return cur
            return None

    async def begin_result(self, prompt: str, session_id: str | None = None) -> PromptResult:
        async with self._lock:
            self._result_counter += 1
            res = PromptResult(
                result_id=f"r_{self._result_counter}",
                prompt=prompt,
                text="",
                session_id=session_id or self.active_session_id,
                status="streaming",
                created_at=time.time(),
            )
            self._streaming_result = res
            self._broadcast("result_start", res.model_dump())
            return res

    async def append_result_delta(self, delta: str, session_id: str | None = None) -> PromptResult:
        async with self._lock:
            if self._streaming_result is None:
                self._result_counter += 1
                self._streaming_result = PromptResult(
                    result_id=f"r_{self._result_counter}",
                    prompt="",
                    text="",
                    session_id=session_id or self.active_session_id,
                    status="streaming",
                    created_at=time.time(),
                )
            self._streaming_result.text += delta
            if session_id:
                self._streaming_result.session_id = session_id
            snap = self._streaming_result.model_copy()
            self._broadcast("result_delta", {"result_id": snap.result_id, "delta": delta, "text": snap.text})
            return snap

    async def finalize_result(
        self,
        text: str | None = None,
        session_id: str | None = None,
        status: str = "done",
    ) -> PromptResult | None:
        async with self._lock:
            cur = self._streaming_result
            final_text = (text if text is not None else (cur.text if cur else "")).strip()
            if not final_text:
                self._streaming_result = None
                return None
            if cur is None:
                self._result_counter += 1
                cur = PromptResult(
                    result_id=f"r_{self._result_counter}",
                    prompt="",
                    text=final_text,
                    session_id=session_id or self.active_session_id,
                    status="error" if status == "error" else "done",
                    created_at=time.time(),
                )
            else:
                cur.text = final_text
                cur.status = "error" if status == "error" else "done"
                if session_id:
                    cur.session_id = session_id
            self._streaming_result = None
            self._latest_result = cur.model_copy()
            self._results_history.insert(0, cur.model_copy())
            if len(self._results_history) > _MAX_RESULT_HISTORY:
                del self._results_history[_MAX_RESULT_HISTORY:]
            self._broadcast("result_done", self._latest_result.model_dump())
            return self._latest_result

    async def snapshot_ui(self, watch_transport: str, agent_ok: bool) -> dict[str, Any]:
        async with self._lock:
            return {
                "bridge": "ok",
                "agent": "ok" if agent_ok else "unreachable",
                "status": self.agent_status,
                "status_message": self.status_message,
                "active_session_id": self.active_session_id,
                "sse_connected": self.sse_connected,
                "watch_transport": watch_transport,
                "recording": self._recording,
                "draft": self._draft_prompt.model_dump() if self._draft_prompt else None,
                "pending_permissions": [p.model_dump() for p in self._pending.values()],
                "streaming_result": self._streaming_result.model_dump() if self._streaming_result else None,
                "latest_result": self._latest_result.model_dump() if self._latest_result else None,
                "history": [r.model_dump() for r in self._results_history],
            }
