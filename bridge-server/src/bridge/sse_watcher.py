"""SSE event watcher (with exponential backoff) and watch<->agent coordinator."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from bridge.agents.base import (
    AgentEvent,
    CodingAgentAdapter,
    PermissionAskedEvent,
    PermissionClearedEvent,
    ResultReadyEvent,
    StatusChangedEvent,
    TextDeltaEvent,
)
from bridge.config import BridgeSettings
from bridge.models import (
    PendingPermission,
    WatchAbortAction,
    WatchAudioChunkAction,
    WatchMicCancelAction,
    WatchMicStartAction,
    WatchMicStopAction,
    WatchPingAction,
    WatchPromptDelAction,
    WatchPromptSendAction,
    WatchRespAction,
    build_clear_payload,
    build_draft_clear_payload,
    build_draft_payload,
    build_perm_payload,
    build_result_payloads,
    build_status_payload,
    parse_watch_action,
)
from bridge.state import BridgeState
from bridge.stt import SpeechTranscriber
from bridge.watch_transport.base import WatchTransport

logger = logging.getLogger(__name__)


class PermissionNotFoundError(KeyError):
    """Raised when attempting to resolve a permission ID not in BridgeState."""


class ActiveSessionNotFoundError(LookupError):
    """Raised when attempting to abort without an active session ID."""


class BridgeCoordinator:
    """Shared orchestration logic invoked by both HTTP endpoints and watch messages."""

    def __init__(
        self,
        settings: BridgeSettings,
        state: BridgeState,
        agent: CodingAgentAdapter,
        transport: WatchTransport,
        transcriber: SpeechTranscriber | None = None,
    ) -> None:
        self.settings = settings
        self.state = state
        self.agent = agent
        self.transport = transport
        self.transcriber = transcriber

    async def _safe_watch_send(self, payload: dict[str, Any]) -> None:
        try:
            await self.transport.send(payload)
        except Exception as exc:
            logger.warning("Failed sending payload to watch (%s): %s", payload.get("t"), exc)

    async def handle_agent_event(self, event: AgentEvent) -> None:
        """Process one normalized AgentEvent, updating BridgeState and notifying the watch."""
        max_chars = self.settings.watch_summary_max_chars
        if isinstance(event, PermissionAskedEvent):
            perm = PendingPermission(
                permission_id=event.permission_id,
                session_id=event.session_id,
                tool=event.tool,
                summary=event.summary,
            )
            await self.state.add_permission(perm)
            payload = build_perm_payload(
                permission_id=perm.permission_id,
                tool=perm.tool,
                summary=perm.summary,
                max_chars=max_chars,
            )
            await self._safe_watch_send(payload)
            return

        if isinstance(event, PermissionClearedEvent):
            await self.state.remove_permission(event.permission_id)
            await self._safe_watch_send(build_clear_payload(event.permission_id))
            return

        if isinstance(event, TextDeltaEvent):
            await self.state.append_result_delta(event.delta, session_id=event.session_id)
            return

        if isinstance(event, ResultReadyEvent):
            finalized = await self.state.finalize_result(text=event.text, session_id=event.session_id)
            if finalized is not None:
                for frame in build_result_payloads(finalized.text):
                    await self._safe_watch_send(frame)
            return

        if isinstance(event, StatusChangedEvent):
            if event.status == "done":
                # Fallback finalize if agent streamed deltas without a separate text.ended event.
                finalized = await self.state.finalize_result(session_id=event.session_id)
                if finalized is not None:
                    for frame in build_result_payloads(finalized.text):
                        await self._safe_watch_send(frame)
            prev_status, prev_msg, _ = await self.state.snapshot_status()
            if prev_status == event.status and prev_msg == event.message:
                await self.state.set_active_session(event.session_id)
                return
            await self.state.set_status(
                status=event.status,
                message=event.message,
                session_id=event.session_id,
            )
            payload = build_status_payload(
                status=event.status,
                message=event.message,
                max_chars=max_chars,
            )
            await self._safe_watch_send(payload)

    async def handle_permission_decision(
        self,
        permission_id: str,
        approve: bool,
    ) -> PendingPermission:
        """Resolve a pending permission via OpenCode (always remember=False) and clear watch UI."""
        perm = await self.state.get_permission(permission_id)
        if perm is None:
            raise PermissionNotFoundError(f"Unknown pending permission: {permission_id}")

        await self.agent.respond_permission(
            session_id=perm.session_id,
            permission_id=perm.permission_id,
            approve=approve,
        )
        await self.state.remove_permission(permission_id)
        await self._safe_watch_send(build_clear_payload(permission_id))

        # If another permission is queued, surface it next.
        next_perm = await self.state.oldest_permission()
        if next_perm is not None:
            await self._safe_watch_send(
                build_perm_payload(
                    permission_id=next_perm.permission_id,
                    tool=next_perm.tool,
                    summary=next_perm.summary,
                    max_chars=self.settings.watch_summary_max_chars,
                )
            )
        return perm

    async def handle_abort(self, session_id: str | None = None) -> str:
        """Abort the specified or currently active coding agent session."""
        _, _, active_sid = await self.state.snapshot_status()
        target_sid = session_id or active_sid
        if not target_sid:
            try:
                target_sid = await self.agent.get_active_session_id()
            except Exception as exc:
                logger.warning("Failed querying active session before abort: %s", exc)
        if not target_sid:
            raise ActiveSessionNotFoundError("No active session to abort")

        await self.agent.abort_session(target_sid)
        await self.state.set_status("idle", "Aborted", session_id=target_sid)
        await self._safe_watch_send(
            build_status_payload(
                status="idle",
                message="Aborted",
                max_chars=self.settings.watch_summary_max_chars,
            )
        )
        return target_sid

    async def handle_prompt(self, prompt: str, session_id: str | None = None) -> str:
        """Queue a non-blocking prompt on OpenCode, creating a session if none is active."""
        _, _, active_sid = await self.state.snapshot_status()
        target_sid = session_id or active_sid
        if not target_sid:
            try:
                target_sid = await self.agent.get_active_session_id()
            except Exception:
                target_sid = None
        if not target_sid:
            target_sid = await self.agent.create_session()

        await self.state.begin_result(prompt=prompt, session_id=target_sid)
        await self.state.set_status("running", "Running prompt", session_id=target_sid)
        await self.agent.submit_prompt(target_sid, prompt)
        await self._safe_watch_send(
            build_status_payload(
                status="running",
                message="Running prompt",
                max_chars=self.settings.watch_summary_max_chars,
            )
        )
        return target_sid

    async def handle_watch_message(self, payload: dict[str, Any]) -> bool:
        """Dispatch an incoming watch -> host JSON dict. Returns True if handled."""
        action = parse_watch_action(payload)
        if action is None:
            logger.debug("Ignoring unrecognized watch payload: %r", payload)
            return False

        if isinstance(action, WatchRespAction):
            try:
                await self.handle_permission_decision(
                    permission_id=action.permission_id,
                    approve=(action.action == "approve"),
                )
            except PermissionNotFoundError:
                logger.info("Watch responded to stale permission %s; sending clear.", action.permission_id)
                await self._safe_watch_send(build_clear_payload(action.permission_id))
            return True

        if isinstance(action, WatchAbortAction):
            try:
                await self.handle_abort()
            except ActiveSessionNotFoundError:
                logger.info("Watch sent abort with no active session.")
                await self._safe_watch_send(
                    build_status_payload("idle", "No active session", self.settings.watch_summary_max_chars)
                )
            return True

        if isinstance(action, WatchMicStartAction):
            logger.info("Watch mic recording started")
            await self.state.start_recording()
            return True

        if isinstance(action, WatchAudioChunkAction):
            await self.state.append_audio_chunk(action.block)
            return True

        if isinstance(action, WatchMicCancelAction):
            logger.info("Watch mic recording stopped/canceled by user")
            await self.state.cancel_recording()
            status, msg, _ = await self.state.snapshot_status()
            await self._safe_watch_send(
                build_status_payload(status, msg, self.settings.watch_summary_max_chars)
            )
            return True

        if isinstance(action, WatchMicStopAction):
            chunks = await self.state.finish_recording()
            total_bytes = sum(len(c) for c in chunks)
            logger.info("Watch mic finished: %d ADPCM chunks (%d bytes)", len(chunks), total_bytes)
            if not chunks or self.transcriber is None:
                status, _, _ = await self.state.snapshot_status()
                await self._safe_watch_send(
                    build_status_payload(
                        status,
                        "No audio received" if not chunks else "STT unavailable",
                        self.settings.watch_summary_max_chars,
                    )
                )
                return True
            try:
                text = await self.transcriber.transcribe_adpcm(chunks)
            except Exception as exc:
                logger.exception("Voice transcription failed: %s", exc)
                status, _, _ = await self.state.snapshot_status()
                await self._safe_watch_send(
                    build_status_payload(
                        status,
                        f"STT error: {exc}",
                        self.settings.watch_summary_max_chars,
                    )
                )
                return True

            logger.info("Watch STT transcript: %r", text)
            if not text.strip():
                status, _, _ = await self.state.snapshot_status()
                await self._safe_watch_send(
                    build_status_payload(
                        status,
                        "No speech heard",
                        self.settings.watch_summary_max_chars,
                    )
                )
                return True

            draft = await self.state.set_draft_prompt(text.strip())
            await self._safe_watch_send(
                build_draft_payload(
                    draft.draft_id,
                    draft.text,
                    self.settings.watch_summary_max_chars,
                )
            )
            return True

        if isinstance(action, WatchPromptDelAction):
            logger.info("Watch user deleted draft prompt %s", action.draft_id)
            await self.state.pop_draft_prompt(action.draft_id)
            await self._safe_watch_send(build_draft_clear_payload(action.draft_id))
            status, msg, _ = await self.state.snapshot_status()
            await self._safe_watch_send(
                build_status_payload(status, msg, self.settings.watch_summary_max_chars)
            )
            return True

        if isinstance(action, WatchPromptSendAction):
            draft = await self.state.pop_draft_prompt(action.draft_id)
            await self._safe_watch_send(build_draft_clear_payload(action.draft_id))
            if draft is None:
                status, msg, _ = await self.state.snapshot_status()
                await self._safe_watch_send(
                    build_status_payload(status, msg, self.settings.watch_summary_max_chars)
                )
                return True
            logger.info("Watch user sent voice prompt %s: %r", action.draft_id, draft.text)
            try:
                await self.handle_prompt(draft.text)
            except Exception as exc:
                logger.exception("Failed sending voice prompt to agent: %s", exc)
                await self.state.set_status("error", f"Prompt error: {exc}")
                await self._safe_watch_send(
                    build_status_payload(
                        "error",
                        f"Prompt error: {exc}",
                        self.settings.watch_summary_max_chars,
                    )
                )
            return True

        if isinstance(action, WatchPingAction):
            status, msg, _ = await self.state.snapshot_status()
            await self._safe_watch_send(
                build_status_payload(status, msg, self.settings.watch_summary_max_chars)
            )
            pending = await self.state.oldest_permission()
            if pending is not None:
                await self._safe_watch_send(
                    build_perm_payload(
                        permission_id=pending.permission_id,
                        tool=pending.tool,
                        summary=pending.summary,
                        max_chars=self.settings.watch_summary_max_chars,
                    )
                )
                return True
            draft = await self.state.get_draft_prompt()
            if draft is not None:
                await self._safe_watch_send(
                    build_draft_payload(
                        draft.draft_id,
                        draft.text,
                        self.settings.watch_summary_max_chars,
                    )
                )
            return True

        return False


class SSEWatcher:
    """Background task streaming agent SSE events with exponential backoff reconnect."""

    def __init__(
        self,
        coordinator: BridgeCoordinator,
        initial_backoff_sec: float = 1.0,
        max_backoff_sec: float = 30.0,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.coordinator = coordinator
        self.initial_backoff_sec = initial_backoff_sec
        self.max_backoff_sec = max_backoff_sec
        self._sleep = sleep_fn
        self._stop = asyncio.Event()
        self.reconnect_delays: list[float] = []

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        delay = self.initial_backoff_sec
        while not self._stop.is_set():
            received_any = False
            try:
                await self.coordinator.state.set_sse_connected(True)
                async for event in self.coordinator.agent.stream_events():
                    if self._stop.is_set():
                        break
                    received_any = True
                    delay = self.initial_backoff_sec
                    await self.coordinator.handle_agent_event(event)
            except asyncio.CancelledError:
                await self.coordinator.state.set_sse_connected(False)
                raise
            except Exception as exc:
                logger.warning("SSE stream disconnected (%s); reconnecting in %.2fs", exc, delay)
            finally:
                await self.coordinator.state.set_sse_connected(False)

            if self._stop.is_set():
                break

            wait_sec = self.initial_backoff_sec if received_any else delay
            self.reconnect_delays.append(wait_sec)
            try:
                await self._sleep(wait_sec)
            except asyncio.CancelledError:
                raise
            delay = min(wait_sec * 2.0, self.max_backoff_sec)


async def run_watch_listener(coordinator: BridgeCoordinator, stop_event: asyncio.Event) -> None:
    """Background loop consuming watch -> host messages from WatchTransport."""
    try:
        async for payload in coordinator.transport.listen():
            if stop_event.is_set():
                break
            try:
                await coordinator.handle_watch_message(payload)
            except Exception as exc:
                logger.exception("Error handling watch message %r: %s", payload, exc)
    except asyncio.CancelledError:
        raise
