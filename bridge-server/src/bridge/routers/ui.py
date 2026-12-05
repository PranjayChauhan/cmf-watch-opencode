"""Local Companion Web UI endpoints (served on 127.0.0.1 alongside the React SPA)."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from bridge.models import AbortResponse, PermissionActionResponse, PromptRequest, PromptResponse
from bridge.sse_watcher import ActiveSessionNotFoundError, PermissionNotFoundError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ui", tags=["ui"])


@router.get("/state")
async def get_ui_state(request: Request) -> dict[str, Any]:
    """Return full bridge + OpenCode + watch snapshot for the React Companion UI."""
    agent_ok = await request.app.state.agent.health()
    return await request.app.state.bridge_state.snapshot_ui(
        watch_transport=request.app.state.settings.watch_transport,
        agent_ok=agent_ok,
    )


@router.get("/events")
async def stream_ui_events(request: Request) -> StreamingResponse:
    """Real-time SSE stream pushing status, text deltas, results, drafts, and permissions."""
    state = request.app.state.bridge_state
    agent = request.app.state.agent
    settings = request.app.state.settings

    async def event_gen():
        queue = state.subscribe()
        try:
            agent_ok = await agent.health()
            init_snap = await state.snapshot_ui(
                watch_transport=settings.watch_transport,
                agent_ok=agent_ok,
            )
            yield f"event: snapshot\ndata: {json.dumps(init_snap, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    ev_type = msg.get("type", "update")
                    payload = json.dumps(msg.get("data", {}), ensure_ascii=False)
                    yield f"event: {ev_type}\ndata: {payload}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            state.unsubscribe(queue)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/prompt", response_model=PromptResponse)
async def ui_submit_prompt(body: PromptRequest, request: Request) -> PromptResponse:
    """Submit a text prompt from the Companion Web UI."""
    coordinator = request.app.state.coordinator
    try:
        session_id = await coordinator.handle_prompt(body.prompt, session_id=body.session_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to submit prompt to agent: {exc}",
        ) from exc
    return PromptResponse(session_id=session_id)


@router.post("/voice-transcribe")
async def ui_voice_transcribe(request: Request) -> dict[str, str]:
    """Transcribe a PCM16 WAV clip recorded in the browser using local faster-whisper."""
    wav_bytes = await request.body()
    if not wav_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty audio payload")
    coordinator = request.app.state.coordinator
    if coordinator.transcriber is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Speech transcriber is not configured",
        )
    text = await coordinator.transcriber.transcribe_wav(wav_bytes)
    return {"text": text}


@router.post("/abort", response_model=AbortResponse)
async def ui_abort(request: Request) -> AbortResponse:
    """Abort the active OpenCode session from the Companion Web UI."""
    coordinator = request.app.state.coordinator
    try:
        session_id = await coordinator.handle_abort()
    except ActiveSessionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to abort session: {exc}",
        ) from exc
    return AbortResponse(session_id=session_id)


@router.post("/permissions/{permission_id}/approve", response_model=PermissionActionResponse)
async def ui_approve_permission(permission_id: str, request: Request) -> PermissionActionResponse:
    """Approve a pending permission strictly once from the Companion Web UI."""
    coordinator = request.app.state.coordinator
    try:
        perm = await coordinator.handle_permission_decision(permission_id=permission_id, approve=True)
    except PermissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return PermissionActionResponse(
        permission_id=perm.permission_id,
        session_id=perm.session_id,
        decision="approve",
        response="once",
    )


@router.post("/permissions/{permission_id}/reject", response_model=PermissionActionResponse)
async def ui_reject_permission(permission_id: str, request: Request) -> PermissionActionResponse:
    """Reject a pending permission from the Companion Web UI."""
    coordinator = request.app.state.coordinator
    try:
        perm = await coordinator.handle_permission_decision(permission_id=permission_id, approve=False)
    except PermissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return PermissionActionResponse(
        permission_id=perm.permission_id,
        session_id=perm.session_id,
        decision="reject",
        response="reject",
    )
