# Emulator Quickstart & Hardware Firmware Guard

> [!CAUTION]
> **Emulator-Only Until Explicitly Approved.**
> All builds, installs, and BLE tests MUST run against the `cmf-watch-utils` QEMU emulator + `netsimd --hci-port`.
> NEVER pass `--address` to `wp2apps` or flash/OTA a physical watch without explicit human confirmation.

## Prerequisites (Windows)

Sibling checkouts expected next to `cmf-watch-agent-bridge/`:
- `../cmf-watch-sdk` (`https://github.com/fmctools/cmf-watch-sdk`)
- `../cmf-watch-utils` (`https://github.com/fmctools/cmf-watch-utils`)

Required host toolchains:
1. **Python 3.12+** and **`uv`**
2. **Rust toolchain** with target `thumbv7em-none-eabi` and component `llvm-tools` (`llvm-objcopy`)
3. **OpenCode CLI** (`opencode serve --port 4096`)
4. **Windows Emulator Runtime** (see `../cmf-watch-sdk/docs/emulator-windows.md`):
   - MSYS2 UCRT64 libraries (`glib2`, `pixman`, `dtc`, `libwinpthread`, `zlib`, `tk`, `gdb-multiarch`)
   - `../cmf-watch-utils/runtime/` containing `qemu-system-arm.exe`, `compat.bin`, `provision-nand.elf`, `nand_id_all.bin`
   - `../cmf-watch-utils/fixtures/nor.bin` prepared via `uv run cmf-watch-utils emu prepare-fixtures`
   - `netsimd.exe` (Android SDK emulator `netsimd`, override path via `WP2_NETSIMD`)

## Step-by-Step Emulator Smoke Test

### 1. Run Setup & Unit Tests

```powershell
.\scripts\setup.ps1
Set-Location bridge-server
uv run pytest -v
Set-Location ..\watch-app
cargo test --target x86_64-pc-windows-msvc
Set-Location ..
```

### 2. Build `.wp2app` Package & Verify Emulator Stack

```powershell
.\scripts\run-emulator-e2e.ps1
```

This script:
1. Checks sibling `../cmf-watch-sdk` and `../cmf-watch-utils`.
2. Compiles `watch-app` for `thumbv7em-none-eabi`, extracts the raw binary with `llvm-objcopy --set-section-flags .data=alloc,load,contents`, and packs `watch-app/target/agent-control.wp2app` via `wp2apps pack`.
3. Validates the package header and size (< 128 KiB) via `wp2apps info`.
4. Checks whether `netsimd.exe`, `qemu-system-arm.exe`, and prepared `fixtures/nor.bin` are present and prints/runs the safe emulator launch sequence using `--hci-port`.

### 3. Manual Virtual BLE Flow (When QEMU + `netsimd` Are Ready)

Terminal 1 — Start `netsimd` on virtual HCI port `6400`:
```powershell
netsimd --instance 71 --hci-port 6400 --no-cli-ui --no-web-ui
```

Terminal 2 — Boot patched `wp2-stock` (`1.0.0.73`) NOR in QEMU attached to `--hci-port 6400`, then install loader + app:
```powershell
Set-Location ..\cmf-watch-sdk
uv run --locked wp2apps install target\loader.wp2app --hci-port 6400
uv run --locked wp2apps install ..\cmf-watch-agent-bridge\watch-app\target\agent-control.wp2app --hci-port 6400
uv run --locked wp2apps list --hci-port 6400
```

Terminal 3 — Start OpenCode and Bridge Server in emulator mode (`WATCH_TRANSPORT=wp2apps_emu`, `WP2APPS_HCI_PORT=6400`):
```powershell
Set-Location ..\cmf-watch-agent-bridge
.\scripts\start-opencode.ps1
# In another terminal:
.\scripts\start-bridge.ps1
```

On the emulated watch: open the stock app list (**list style**, not waterfall) → **Custom Apps** → **agent-control**.
Trigger a tool permission request in OpenCode: the watch switches to **Approval View**; tapping **Approve** or **Reject** resolves the live OpenCode permission request.

---

## Mandatory Firmware Version Check (Before Any Future Physical Hardware Step)

Before ever enabling `ALLOW_HARDWARE_BLE=true` or touching a real watch:

1. **Confirm Hardware & Stock Firmware**:
   - Device: **Nothing CMF Watch Pro 2**
   - Board: **JX402**
   - Stock Firmware: **`1.0.0.73`** (exact match required; memory addresses in `cmf-watch-sdk` are valid for `JX402` `1.0.0.73` only)
2. **Confirm Stub + NAND Loader Installed**:
   - Verify the watch runs the `cmf-watch-sdk` stub (`1.0.0.73-fmc`) and ABI ≥ 1.2 loader (`loader.wp2app`) so apps install over BLE without reflashing firmware.
3. **Disable Phone Bluetooth**:
   - The watch supports one BLE central at a time; turn off Nothing X / phone Bluetooth while pairing to the PC bridge.
4. **Explicit Opt-In Required**:
   - Only after explicit owner confirmation, set `WATCH_TRANSPORT=wp2apps_ble`, `ALLOW_HARDWARE_BLE=true`, and `WP2APPS_BLE_ADDRESS=<device-id>` in your local gitignored `.env`.
