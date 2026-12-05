# CMF Watch Pro 2 Native Agent Control App + Bridge

A watch-first **Approve / Reject / Abort + Status** control surface for the **Nothing CMF Watch Pro 2** built with `fmctools/cmf-watch-sdk` (Rust, ABI 1.1 host messaging + ABI 1.2 LVGL UI), paired with a Windows **Python / FastAPI bridge server** connected to **OpenCode** (`opencode serve --port 4096`).

Everything is built, unit-tested, and verified **100% in the emulator (`netsimd --hci-port`) and mock transport** without touching physical watch hardware.

## Safety & Guardrails

1. **Emulator-Only Until Explicitly Approved**: Never run `--address` installs, BLE writes, or OTA commands against a physical watch without explicit human confirmation. `Wp2AppsCliTransport` strictly refuses `--address` unless both `WATCH_TRANSPORT=wp2apps_ble` and `ALLOW_HARDWARE_BLE=true` are explicitly set.
2. **Firmware Version Guard**: `cmf-watch-sdk` targets **CMF Watch Pro 2, board JX402, stock firmware `1.0.0.73`** (stub + NAND loader). Always verify your watch's board and firmware version before any future hardware step.
3. **Human-in-the-Loop Approvals**: Watch **Approve** taps always send `{"response": "once", "remember": false}` (OpenCode v1) or `{"decision": "once"}` (OpenCode v2) so an accidental tap never grants session-wide permissions.
4. **Localhost & Authenticated Defaults**:
   - `opencode serve` binds strictly to `127.0.0.1:4096` with `OPENCODE_SERVER_PASSWORD`.
   - `bridge-server` binds to `127.0.0.1:8787` and requires `Authorization: Bearer <BRIDGE_API_KEY>` on all `/api/v1/*` routes.
5. **Secrets & Privacy Hygiene**: `.env` is gitignored. Never commit API keys, passwords, Bluetooth MAC addresses, channel keys (`K`), pairing secrets, firmware dumps, or vendor binaries.

## Repository Layout

```text
cmf-watch-agent-bridge/
├── README.md
├── .gitignore
├── .env.example
├── scripts/
│   ├── setup.ps1
│   ├── start-opencode.ps1
│   ├── start-bridge.ps1
│   └── run-emulator-e2e.ps1
├── bridge-server/         # Python 3.12+ / FastAPI / httpx / uv
├── watch-app/             # Rust no_std cmf-wp2-app (ABI 1.1 + ABI 1.2 LVGL)
└── docs/
    ├── architecture.md
    ├── protocol.md
    └── emulator-quickstart.md
```

Sibling repositories expected next to this folder:
- `../cmf-watch-sdk` (`fmctools/cmf-watch-sdk`)
- `../cmf-watch-utils` (`fmctools/cmf-watch-utils`)

## Quick Start (Windows PowerShell)

```powershell
# 1. Verify tools, sync bridge-server venv, generate .env secrets
.\scripts\setup.ps1

# 2. Run Bridge Server tests (mock watch transport)
Set-Location bridge-server
uv run pytest -v

# 3. Run Rust Watch App unit tests
Set-Location ..\watch-app
cargo test --target x86_64-pc-windows-msvc

# 4. Build .wp2app and verify emulator E2E prerequisites / sequence
Set-Location ..
.\scripts\run-emulator-e2e.ps1
```

## Documentation

- [Architecture](docs/architecture.md)
- [Watch ↔ Bridge Protocol](docs/protocol.md)
- [Emulator Quickstart & Firmware Guard](docs/emulator-quickstart.md)
- [Watch App Notes](watch-app/README.md)
