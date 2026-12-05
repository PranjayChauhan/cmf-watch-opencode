# CMF Watch Pro 2 OpenCode App (`OpenCode`)

Native `no_std` Rust app for the Nothing CMF Watch Pro 2 (`cmf-watch-sdk`, ABI 1.1 host messaging + ABI 1.2 LVGL UI) with the official 96×96 OpenCode launcher icon (`icon.png`).

## Screens

1. **Status View (default)**:
   - Connection badge (`Connected` / `Waiting`)
   - Agent state pill (`IDLE` / `RUNNING` / `DONE` / `ERROR`)
   - Status summary card
   - **Mic** button (starts voice prompt recording) and conditional **Abort** button (when `RUNNING`)
2. **Recording / Transcribing View (when Mic is tapped)**:
   - Live audio level bar (`LISTENING` + elapsed seconds up to 15 s)
   - **Cancel** and **Stop** buttons (streams 8 kHz IMA ADPCM over BLE to `faster-whisper` STT on PC)
3. **Voice Prompt Review View (when transcription returns)**:
   - Displays the transcribed prompt text
   - **Delete** (red) discards the draft; **Send** (green) submits the full prompt to OpenCode
4. **Approval View (when `perm` arrives)**:
   - Tool name header (e.g. `bash`, `edit`)
   - Wrapped command/summary card sized for the 466×466 round display
   - Large high-contrast **Reject** (red) and **Approve** (green) touch buttons with 500 ms debounce and `"Sending..."` state

## Host Unit Tests

Run protocol parsing/encoding, state machine, round-screen geometry, and `wp2-core` ABI 1.2 LVGL batch validation tests on Windows:

```powershell
cargo test --target x86_64-pc-windows-msvc
```

## Build `.wp2app` Artifact (Emulator-Only)

Use the root PowerShell helper script (requires `thumbv7em-none-eabi`, `llvm-objcopy`, and `../cmf-watch-sdk`):

```powershell
..\scripts\run-emulator-e2e.ps1
```
