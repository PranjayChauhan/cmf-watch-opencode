"""Authenticated /api/v1/* endpoints for prompts, permission approvals, aborts, and mock watch debug."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from bridge.auth import require_bearer_token
from bridge.models import (
    AbortResponse,
    PermissionActionResponse,
    PromptRequest,
    PromptResponse,
    SimulateWatchActionRequest,
)
from bridge.sse_watcher import ActiveSessionNotFoundError, PermissionNotFoundError
from bridge.watch_transport.mock import MockWatchTransport

router = APIRouter(
    prefix="/api/v1",
    tags=["agent"],
    dependencies=[Depends(require_bearer_token)],
)


@router.post("/prompt", response_model=PromptResponse)
async def queue_prompt(body: PromptRequest, request: Request) -> PromptResponse:
    """Queue a non-blocking prompt on the active coding agent."""
    coordinator = request.app.state.coordinator
    try:
        session_id = await coordinator.handle_prompt(body.prompt, session_id=body.session_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to submit prompt to agent: {exc}",
        ) from exc
    return PromptResponse(session_id=session_id)


@router.post("/permissions/{permission_id}/approve", response_model=PermissionActionResponse)
async def approve_permission(permission_id: str, request: Request) -> PermissionActionResponse:
    """Approve a pending permission strictly once (remember=false)."""
    coordinator = request.app.state.coordinator
    try:
        perm = await coordinator.handle_permission_decision(permission_id, approve=True)
    except PermissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to approve permission on agent: {exc}",
        ) from exc
    return PermissionActionResponse(
        permission_id=perm.permission_id,
        session_id=perm.session_id,
        decision="approve",
        response="once",
        remember=False,
    )


@router.post("/permissions/{permission_id}/reject", response_model=PermissionActionResponse)
async def reject_permission(permission_id: str, request: Request) -> PermissionActionResponse:
    """Reject a pending permission (remember=false)."""
    coordinator = request.app.state.coordinator
    try:
        perm = await coordinator.handle_permission_decision(permission_id, approve=False)
    except PermissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to reject permission on agent: {exc}",
        ) from exc
    return PermissionActionResponse(
        permission_id=perm.permission_id,
        session_id=perm.session_id,
        decision="reject",
        response="reject",
        remember=False,
    )


@router.post("/sessions/{session_id}/abort", response_model=AbortResponse)
async def abort_session(session_id: str, request: Request) -> AbortResponse:
    """Emergency-abort the specified coding agent session."""
    coordinator = request.app.state.coordinator
    try:
        aborted_sid = await coordinator.handle_abort(session_id=session_id)
    except ActiveSessionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to abort session on agent: {exc}",
        ) from exc
    return AbortResponse(session_id=aborted_sid)


@router.post("/debug/simulate-watch-action")
async def simulate_watch_action(
    body: SimulateWatchActionRequest,
    request: Request,
) -> dict[str, Any]:
    """Debug endpoint (mock transport only) to inject a simulated watch -> host action."""
    transport = request.app.state.transport
    if not isinstance(transport, MockWatchTransport):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Debug watch simulation is only enabled when WATCH_TRANSPORT=mock",
        )
    coordinator = request.app.state.coordinator
    handled = await coordinator.handle_watch_message(body.payload)
    return {
        "handled": handled,
        "sent_to_watch": list(transport.sent_messages),
    }
