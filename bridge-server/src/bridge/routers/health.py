"""Health endpoint (GET /health)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from bridge.models import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    """Report bridge health, upstream agent reachability, SSE state, and pending permissions."""
    agent_ok = await request.app.state.agent.health()
    state = request.app.state.bridge_state
    transport = request.app.state.transport
    return HealthResponse(
        bridge="ok",
        agent="ok" if agent_ok else "unreachable",
        sse_connected=state.sse_connected,
        watch_transport=transport.name,
        pending_permissions=state.pending_count,
    )
