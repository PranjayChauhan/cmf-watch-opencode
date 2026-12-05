# Watch ↔ Bridge Message Protocol

All host/watch messages travel over the `cmf-watch-sdk` **ABI 1.1 host data channel**, which enforces a hard maximum payload length of **128 bytes** (`MSG_MAX = 128`) in both directions.

Every message is compact, single-line UTF-8 JSON with no extra whitespace (`separators=(",", ":")`).

## Budget Enforcement

- ABI 1.1 frame payload limit: **128 bytes** (hard cap).
- Bridge summary truncation limit: `WATCH_SUMMARY_MAX_CHARS` (default `120`), automatically tightened further if the serialized JSON frame would exceed 128 bytes so every emitted frame is guaranteed valid for `wp2apps send` / `Api::send`.
- Unknown or malformed JSON payloads are safely ignored without crashing either side.

## Host → Watch Messages

| Type (`t`) | Compact Payload Example | Watch UI Behavior |
| :--- | :--- | :--- |
| `status` | `{"t":"status","s":"idle","m":"Ready"}` | Updates connection state to Connected, sets status badge (`idle` / `running` / `done` / `error`), shows short message, and displays **Abort** button when `s == "running"`. |
| `perm` | `{"t":"perm","id":"perm_123","tool":"bash","m":"Run pytest?"}` | Wakes screen (`keep_screen_on` for 20 s), triggers alert haptic, and switches to **Approval View** showing tool name, wrapped summary, and **Approve** + **Reject** buttons. |
| `clear` | `{"t":"clear","id":"perm_123"}` | Clears the pending approval view if `id` matches (or if `id` is empty) and returns to **Status View**. |
| `draft` | `{"t":"draft","id":"d_1","m":"Run pytest on bridge"}` | Opens **Voice Prompt Review View** with the transcribed text and **Delete** + **Send** buttons. |
| `draft_clear` | `{"t":"draft_clear","id":"d_1"}` | Clears the prompt review view and returns to **Status View**. |

### Valid `status` values (`s`)
- `"idle"` — Waiting for work / ready
- `"running"` — Agent actively executing (shows **Abort** button)
- `"done"` — Last run completed successfully
- `"error"` — Last run failed or agent unreachable

## Watch → Host Messages

| Action (`t`) | Compact Payload Example | Bridge Server Behavior |
| :--- | :--- | :--- |
| **Approve** (`resp`) | `{"t":"resp","id":"perm_123","a":"approve"}` | Looks up `perm_123` in `BridgeState`, calls OpenCode `POST /session/{sid}/permissions/perm_123` with `{"response":"once","remember":false}` (v2: `{"decision":"once"}`), clears state, and sends `clear` back to the watch. |
| **Reject** (`resp`) | `{"t":"resp","id":"perm_123","a":"reject"}` | Looks up `perm_123` in `BridgeState`, calls OpenCode `POST /session/{sid}/permissions/perm_123` with `{"response":"reject","remember":false}` (v2: `{"decision":"reject"}`), clears state, and sends `clear` back to the watch. |
| **Abort** (`abort`) | `{"t":"abort"}` | Calls OpenCode `POST /session/{active_sid}/abort` (v2: `POST /api/session/{active_sid}/interrupt`) to halt the active run, then sends an updated `status` message. |
| **Ping** (`ping`) | `{"t":"ping"}` | Bridge replies with the current `status` payload, followed immediately by the oldest active pending `perm` payload (or pending `draft`) if one exists. |
| **Mic Control** | `{"t":"mic_start"}`, `{"t":"mic_stop"}`, `{"t":"mic_cancel"}` | Starts, finishes (runs local `faster-whisper` STT and emits `draft`), or cancels audio recording. |
| **Audio Chunk** | Binary `[b'A', seq: u8, <ADPCM block>]` | 8 kHz mono 4-bit IMA ADPCM speech frames (≤ 125 bytes per frame). |
| **Voice Prompt** | `{"t":"prompt_send","id":"d_1"}` / `{"t":"prompt_del","id":"d_1"}` | Submits the full transcribed prompt to OpenCode or deletes the draft, then emits `draft_clear`. |

## Reliability & UX Guarantees

1. **Startup Sync**: On launch and on `RESUME`, the watch sends `{"t":"ping"}` (retrying every 3 s while no host message has arrived) so pending desktop approvals appear immediately.
2. **Tap Debounce**: Pressing **Approve**, **Reject**, or **Abort** locks buttons for **500 ms** and displays `"Sending..."` until the host acknowledges with `clear` or `status`.
3. **Never Blanket-Approve**: The bridge hard-codes `remember: false` and `response: "once"` for all watch approvals regardless of request payload.
