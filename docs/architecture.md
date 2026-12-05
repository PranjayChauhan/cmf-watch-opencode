# Architecture

## System Overview

```text
┌────────────────────────┐      BLE / Virtual H4 (netsimd)       ┌─────────────────────────────┐
│  CMF Watch Pro 2 App   │ ◄────────── compact JSON ───────────► │   PC Bridge Server (8787)   │
│  (Rust / cmf-wp2-app)  │   ABI 1.1 host channel (<= 128 B)     │  FastAPI + httpx + asyncio  │
│  ABI 1.2 LVGL UI       │                                       │  - BridgeState (in-memory)  │
└────────────────────────┘                                       │  - WatchTransport           │
                                                                 │  - SSEWatcher (backoff)     │
                                                                 │  - CodingAgentAdapter       │
                                                                 └──────────────┬──────────────┘
                                                                                │ HTTP + SSE (Basic Auth)
                                                                                │ 127.0.0.1:4096
                                                                                ▼
                                                                 ┌─────────────────────────────┐
                                                                 │  OpenCode Headless Server   │
                                                                 │  opencode serve --port 4096 │
                                                                 └─────────────────────────────┘
```

## Components

### 1. Rust Watch App (`/watch-app`)
- Targets `thumbv7em-none-eabi` using `cmf-wp2-app` from `../cmf-watch-sdk`.
- Uses **ABI 1.1** (`Api::send` / `Api::recv`) for ≤ 128-byte JSON host messaging and **ABI 1.2** (`cmf_wp2_app::lv::Batch` + `stock` helpers) for crisp round-screen LVGL UI.
- Two screens:
  - **Status View (default)**: Connection indicator (`Connected` / `Waiting`), agent state badge (`Idle` / `Running` / `Done` / `Error`), status summary line, and an **Abort** button visible when `Running`.
  - **Approval View**: Triggered when a `perm` payload arrives. Displays tool name, truncated summary wrapped for the 466×466 round display, and large high-contrast **Approve** (green) and **Reject** (red) buttons with 500 ms tap debounce and immediate `"Sending..."` feedback.
- Sends `{"t":"ping"}` on startup (and periodically while disconnected) so the watch immediately syncs with any pending approval on the PC.
- Pure protocol and state/UI logic (`src/protocol.rs`, `src/ui.rs`) is host-testable via `cargo test --target x86_64-pc-windows-msvc` and validates every LVGL command batch against `wp2-core::lvcmd::validate`.

### 2. PC Bridge Server (`/bridge-server`)
- **Configuration (`config.py`)**: Powered by `pydantic-settings`, loading `.env`.
- **Authentication (`auth.py`)**: Constant-time Bearer token verification (`Authorization: Bearer <BRIDGE_API_KEY>`) for all `/api/v1/*` endpoints.
- **State (`state.py`)**: Tracks active session ID, current agent status, pending permission requests (`permission_id -> PendingPermission`), and SSE connectivity.
- **Agent Adapters (`agents/`)**:
  - `base.py`: `CodingAgentAdapter` abstract interface (`health`, `get_active_session_id`, `create_session`, `submit_prompt`, `respond_permission`, `abort_session`, `stream_events`).
  - `opencode.py`: `OpenCodeAdapter` with HTTP Basic Auth. Supports OpenCode v1 endpoints (`GET /global/health`, `GET /session/status`, `POST /session`, `POST /session/{id}/prompt_async`, `POST /session/{id}/permissions/{permissionID}`, `POST /session/{id}/abort`, `GET /event`) as well as OpenCode v2 (`OPENCODE_API_MODE=v2` or `auto`: `/api/info`, `/api/session/active`, `/api/session/{id}/prompt`, `/api/session/{id}/permission/{requestID}/reply`, `/api/session/{id}/interrupt`, `/api/event`).
  - `antigravity.py`: Extensible stub adapter for adding Google Antigravity or other agents later without modifying the watch app.
- **SSE Watcher (`sse_watcher.py`)**: Background asyncio task subscribing to agent SSE events with automatic exponential backoff reconnect (`1s → 2s → 4s → ... → 30s`). Translates permission events into compact `perm` payloads (≤ 120 chars), resolved events into `clear` payloads, and execution state changes into `status` payloads.
- **Watch Transports (`watch_transport/`)**:
  - `base.py`: `WatchTransport` abstract interface (`send(payload)`, `listen()`).
  - `mock.py`: `MockWatchTransport` for fast unit/integration testing + optional debug simulation endpoint (`POST /api/v1/debug/simulate-watch-action`).
  - `wp2apps_cli.py`: `Wp2AppsCliTransport` wrapping `uv run --locked wp2apps` in `../cmf-watch-sdk`. Uses `--hci-port <port>` in emulator mode and enforces a strict safety guard refusing `--address` unless `WATCH_TRANSPORT=wp2apps_ble` AND `ALLOW_HARDWARE_BLE=true`.

## Adding More Agents Later

1. Create a new adapter module in `bridge-server/src/bridge/agents/<your_agent>.py` implementing `CodingAgentAdapter`.
2. Register the provider name in `bridge-server/src/bridge/agents/__init__.py`.
3. Set `AGENT_PROVIDER=<your_agent>` in `.env`.

No changes are required to the watch protocol or Rust watch app.
