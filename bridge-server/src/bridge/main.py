"""FastAPI application entry point and lifecycle orchestration."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from bridge.agents import CodingAgentAdapter, create_agent_adapter
from bridge.config import BridgeSettings
from bridge.routers import agent as agent_router
from bridge.routers import health as health_router
from bridge.routers import ui as ui_router
from bridge.sse_watcher import BridgeCoordinator, SSEWatcher, run_watch_listener
from bridge.state import BridgeState
from bridge.stt import FasterWhisperTranscriber, SpeechTranscriber
from bridge.watch_transport import WatchTransport, create_watch_transport

logger = logging.getLogger(__name__)


def create_app(
    settings: BridgeSettings | None = None,
    agent: CodingAgentAdapter | None = None,
    transport: WatchTransport | None = None,
    transcriber: SpeechTranscriber | None = None,
    start_background_tasks: bool = True,
) -> FastAPI:
    """Create and wire the FastAPI bridge server application."""
    cfg = settings or BridgeSettings()
    agent_adapter = agent or create_agent_adapter(cfg)
    watch_transport = transport or create_watch_transport(cfg)
    stt_service = transcriber or FasterWhisperTranscriber(
        model_name=cfg.stt_model,
        device=cfg.stt_device,
    )
    bridge_state = BridgeState()
    coordinator = BridgeCoordinator(
        settings=cfg,
        state=bridge_state,
        agent=agent_adapter,
        transport=watch_transport,
        transcriber=stt_service,
    )
    sse_watcher = SSEWatcher(
        coordinator=coordinator,
        initial_backoff_sec=cfg.sse_backoff_initial_sec,
        max_backoff_sec=cfg.sse_backoff_max_sec,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop_event = asyncio.Event()
        tasks: list[asyncio.Task[None]] = []
        if start_background_tasks:
            # Optional live OpenAPI inspection on startup (non-fatal if OpenCode is offline)
            try:
                openapi = await agent_adapter.inspect_openapi()
                if openapi:
                    logger.info(
                        "Inspected live agent OpenAPI spec (%d paths).",
                        len(openapi.get("paths", {})),
                    )
            except Exception as exc:
                logger.debug("Startup OpenAPI inspection skipped: %s", exc)

            tasks.append(asyncio.create_task(sse_watcher.run(), name="bridge-sse-watcher"))
            tasks.append(
                asyncio.create_task(
                    run_watch_listener(coordinator, stop_event),
                    name="bridge-watch-listener",
                )
            )
        try:
            yield
        finally:
            stop_event.set()
            sse_watcher.stop()
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await watch_transport.close()
            await agent_adapter.close()

    app = FastAPI(
        title="CMF Watch Pro 2 Agent Control Bridge",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.agent = agent_adapter
    app.state.transport = watch_transport
    app.state.bridge_state = bridge_state
    app.state.coordinator = coordinator
    app.state.sse_watcher = sse_watcher

    app.include_router(health_router.router)
    app.include_router(agent_router.router)
    app.include_router(ui_router.router)

    # Serve built React Companion Web UI from web-ui/dist when present.
    web_dist = Path(__file__).resolve().parents[3] / "web-ui" / "dist"
    assets_dir = web_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-ui-assets")
    index_html = web_dist / "index.html"
    if index_html.is_file():

        @app.get("/", include_in_schema=False)
        async def serve_companion_index() -> FileResponse:
            return FileResponse(str(index_html))

    return app


app = create_app()
