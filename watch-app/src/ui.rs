//! State machine and ABI 1.2 LVGL UI for the CMF Watch Pro 2 OpenCode app.
//!
//! Default screen is the Kokonut UI `ai-voice` control (`kokonutui.com/r/ai-voice.json`):
//!   - Centered circular mic/stop button (vector mic glyph when idle, red rounded square when recording)
//!   - Centered tabular `00:00` timer with REC indicator dot
//!   - Centered 20-bar 70 ms scrolling waveform (resting flat bars when idle, live speech bars when recording)
//!   - Contextual bottom controls (`Tap to speak` / `Result` when idle; `Stop` + `Send` when recording)
//!
//! Additional states:
//!   - Running View: `transitions.dev` 4x4 Matrix dot loader + live OpenCode task phase + `Abort`
//!   - Prompt Review View: `transitions.dev` Streaming Text word-by-word reveal + `Delete` / `Send`
//!   - Result View: Plain-text Streaming Text reveal inside a crown-scrollable card (`b.scroll_bar` + `b.knob`)
//!   - Approval View: One-shot tool permission approval (`Reject` / `Approve`)

use crate::protocol::{AgentState, FixedStr, HostMsg};
use cmf_wp2_app::lv::*;
use cmf_wp2_app::stock;

/// Secondary smaller stock font slot (slot 0 is `stock::SYSTEM_FONT` = F32M).
pub const SMALL_FONT: u8 = 1;
/// Button tap debounce lock duration in milliseconds.
pub const DEBOUNCE_MS: u32 = 500;
/// Fallback timeout to clear "Sending..." if the host never replies.
pub const SEND_TIMEOUT_MS: u32 = 10_000;
/// Fallback timeout to clear "Transcribing..." if STT does not respond.
pub const TRANSCRIBE_TIMEOUT_MS: u32 = 25_000;

// Transitions.dev Matrix dot loader tokens (--matrix-cycle: 1200ms, calm 120ms tick for low watch CPU)
pub const MATRIX_DOTS: usize = 16;
pub const MATRIX_CYCLE_MS: u32 = 1200;
pub const MATRIX_FRAME_MS: u32 = 120;
const TWINKLE_ORDER: [u32; MATRIX_DOTS] = [7, 2, 11, 5, 14, 9, 0, 12, 3, 15, 6, 10, 13, 1, 8, 4];

// Kokonut UI ai-voice waveform tokens (12 bars, 120ms sample for smooth low-CPU watch rendering)
pub const VOICE_BARS: usize = 12;
pub const VOICE_SAMPLE_MS: u32 = 120;
const VOICE_BAR_W: i32 = 12;
const VOICE_BAR_GAP: i32 = 6;
const VOICE_BAR_MIN_H: i32 = 8;
const VOICE_BAR_MAX_H: i32 = 54;

// Transitions.dev Streaming Text Remix tokens (--p30-word-gap: 60ms, --p30-word-dur: 300ms)
pub const STREAM_WORD_GAP_MS: u32 = 60;
pub const STREAM_WORD_DUR_MS: u32 = 300;

// Dark OLED palette matching Kokonut UI & transitions.dev
pub const COLOR_SURFACE_DARK: i32 = 0x10A2; // #131315 card background
pub const COLOR_SURFACE_PILL: i32 = 0x18E4; // #1C1C20 subtle pill / idle voice ring bg
pub const COLOR_SURFACE_PRESSED: i32 = 0x2966; // #2A2A32 pressed dark pill
pub const COLOR_BORDER_DARK: i32 = 0x2945; // #27272A hairline border
pub const COLOR_BORDER_RING: i32 = 0x39E8; // #3F3F46 idle voice ring border
pub const COLOR_PRIMARY_BG: i32 = 0xF79E; // #F4F4F5 white primary pill
pub const COLOR_PRIMARY_PRESSED: i32 = 0xCE79; // #C8C8CC pressed white pill
pub const COLOR_PRIMARY_TEXT: i32 = 0x0841; // #09090B dark text on white pill
pub const COLOR_TEXT_PRIMARY: i32 = 0xF79E; // #F4F4F5 foreground
pub const COLOR_TEXT_MUTED: i32 = 0x8C71; // #8E8E98 muted foreground
pub const COLOR_TEXT_DIM: i32 = 0x528A; // #52525B idle timer / resting bars
pub const COLOR_EMERALD: i32 = 0x3693; // #34D399 connected / result accent
pub const COLOR_AMBER: i32 = 0xFD20; // #FFA500 waiting / transcribing
pub const COLOR_REC_BG: i32 = 0x3882; // #3B1214 soft red recording circle bg
pub const COLOR_REC_PRESSED: i32 = 0x58E3; // #5C1C1E pressed red circle
pub const COLOR_REC_RED: i32 = 0xEA28; // #EF4444 Kokonut stop square & REC dot
pub const COLOR_DANGER_BG: i32 = 0x4882; // #4A1214 crimson pill
pub const COLOR_DANGER_PRESSED: i32 = 0x7104; // #732024 pressed crimson
pub const COLOR_DANGER_ACCENT: i32 = 0xFB8E; // #F87171 soft coral-red
pub const COLOR_APPROVE_BG: i32 = 0x1326; // #126434 dark emerald pill
pub const COLOR_APPROVE_PRESSED: i32 = 0x1C88; // #1D9044 pressed emerald

// Geometry verified against 466x466 round AMOLED safe area
const CONN_DOT_Y: i16 = 32;
const VOICE_CIRCLE_Y: i16 = 66;
const VOICE_CIRCLE_SIZE: i32 = 108;
const VOICE_TIMER_Y: i16 = 188;
const VOICE_WAVE_Y: i16 = 234;
const VOICE_WAVE_W: i32 =
    VOICE_BARS as i32 * VOICE_BAR_W + (VOICE_BARS as i32 - 1) * VOICE_BAR_GAP; // 236 px
const VOICE_WAVE_H: i32 = 58;
const VOICE_CAPTION_Y: i16 = 306;
const VOICE_RESULT_BTN_Y: i16 = 348;
const VOICE_RESULT_BTN_W: i32 = 168;
const VOICE_RESULT_BTN_H: i32 = 54;
const VOICE_ROW_Y: i16 = 312;
const SMALL_BTN_W: i32 = 156;
const SMALL_BTN_H: i32 = 72;
const SMALL_BTN_GAP: i32 = 12;

// Running (Matrix Dot Loader) View
const MATRIX_DOT_SIZE: i32 = 8;
const MATRIX_DOT_GAP: i32 = 8;
const MATRIX_GRID_SIZE: i32 = MATRIX_DOT_SIZE * 4 + MATRIX_DOT_GAP * 3; // 56x56 px
const RUN_CARD_Y: i16 = 102;
const RUN_CARD_W: i32 = 368;
const RUN_CARD_H: i32 = 186;
const RUN_ABORT_Y: i16 = 316;
const RUN_ABORT_W: i32 = 180;
const RUN_ABORT_H: i32 = 72;

// Prompt Review View
const DRAFT_HEADER_Y: i16 = 46;
const DRAFT_CARD_Y: i16 = 92;
const DRAFT_CARD_W: i32 = 364;
const DRAFT_CARD_H: i32 = 176;
const DRAFT_ROW_Y: i16 = 290;

// Crown-Scrollable Plain-Text Result View
const RESULT_HEADER_Y: i16 = 40;
const RESULT_CARD_Y: i16 = 82;
const RESULT_CARD_W: i32 = 356;
const RESULT_CARD_H: i32 = 218;
const RESULT_ROW_Y: i16 = 316;
const RESULT_BTN_W: i32 = 156;
const RESULT_BTN_H: i32 = 68;

// Approval View
const APPR_HEADER_Y: i16 = 40;
const APPR_TOOL_Y: i16 = 74;
const APPR_CARD_Y: i16 = 118;
const APPR_CARD_W: i32 = 380;
const APPR_CARD_H: i32 = 154;
const APPR_ROW_Y: i16 = 288;
const APPR_BTN_W: i32 = 168;
const APPR_BTN_H: i32 = 84;
const APPR_BTN_GAP: i32 = 12;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct PendingApproval {
    pub id: FixedStr<40>,
    pub tool: FixedStr<24>,
    pub msg: FixedStr<120>,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct DraftPrompt {
    pub id: FixedStr<40>,
    pub msg: FixedStr<120>,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum VoicePhase {
    Idle,
    Recording,
    Transcribing,
    Review,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub struct ApplyFx {
    pub changed: bool,
    pub wake_and_buzz: bool,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum UiAction {
    Approve,
    Reject,
    Abort,
    VoiceToggle,
    MicStart,
    MicStop,
    MicCancel,
    PromptSend,
    PromptDelete,
    OpenResult,
    CloseResult,
}

/// Compute RGB565 dot color at `now_ms` using transitions.dev `matrix-loader` twinkle timing.
pub fn matrix_dot_color(now_ms: u32, idx: usize) -> i32 {
    let delay = TWINKLE_ORDER[idx % MATRIX_DOTS] * MATRIX_CYCLE_MS / (MATRIX_DOTS as u32);
    let phase = now_ms.wrapping_sub(delay) % MATRIX_CYCLE_MS;
    let intensity: u32 = if phase < 180 {
        phase * 256 / 180
    } else if phase < 540 {
        (540 - phase) * 256 / 360
    } else {
        0
    };
    let r = 63 + (185 * intensity / 256);
    let g = 63 + (185 * intensity / 256);
    let b = 70 + (180 * intensity / 256);
    (((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)) as i32
}

/// Count whitespace-delimited words in `text`.
pub fn count_words(text: &str) -> usize {
    let mut words = 0usize;
    let mut in_word = false;
    for &b in text.as_bytes() {
        if b.is_ascii_whitespace() {
            in_word = false;
        } else if !in_word {
            in_word = true;
            words += 1;
        }
    }
    words
}

/// Return the UTF-8 prefix slice of `text` containing at most `max_words` words.
pub fn words_prefix(text: &str, max_words: usize) -> &str {
    if max_words == 0 {
        return "";
    }
    let bytes = text.as_bytes();
    let mut words = 0usize;
    let mut in_word = false;
    for (i, &b) in bytes.iter().enumerate() {
        if b.is_ascii_whitespace() {
            if in_word && words >= max_words {
                return &text[..i];
            }
            in_word = false;
        } else if !in_word {
            in_word = true;
            words += 1;
        }
    }
    text
}

pub struct AppModel {
    pub connected: bool,
    pub agent_state: AgentState,
    pub status_msg: FixedStr<120>,
    pub pending: Option<PendingApproval>,
    pub voice_phase: VoicePhase,
    pub draft: Option<DraftPrompt>,
    pub result_text: FixedStr<512>,
    pub show_result: bool,
    pub rec_started_at: u32,
    pub rec_elapsed_sec: u8,
    pub rec_peak_pending: i32,
    pub voice_bars: [u8; VOICE_BARS],
    pub voice_next_sample_at: u32,
    pub matrix_phase_ms: u32,
    pub matrix_next_at: u32,
    pub stream_words_shown: usize,
    pub stream_total_words: usize,
    pub stream_started_at: u32,
    pub stream_next_at: u32,
    pub stream_opa: u8,
    pub res_words_shown: usize,
    pub res_total_words: usize,
    pub res_started_at: u32,
    pub res_next_at: u32,
    pub res_opa: u8,
    pub sending: bool,
    pub lock_until: Option<u32>,
    pub send_deadline: Option<u32>,
    pub transcribe_deadline: Option<u32>,
}

impl AppModel {
    pub const fn new() -> Self {
        Self {
            connected: false,
            agent_state: AgentState::Idle,
            status_msg: FixedStr::new(),
            pending: None,
            voice_phase: VoicePhase::Idle,
            draft: None,
            result_text: FixedStr::new(),
            show_result: false,
            rec_started_at: 0,
            rec_elapsed_sec: 0,
            rec_peak_pending: 0,
            voice_bars: [VOICE_BAR_MIN_H as u8; VOICE_BARS],
            voice_next_sample_at: 0,
            matrix_phase_ms: 0,
            matrix_next_at: 0,
            stream_words_shown: 0,
            stream_total_words: 0,
            stream_started_at: 0,
            stream_next_at: 0,
            stream_opa: 255,
            res_words_shown: 0,
            res_total_words: 0,
            res_started_at: 0,
            res_next_at: 0,
            res_opa: 255,
            sending: false,
            lock_until: None,
            send_deadline: None,
            transcribe_deadline: None,
        }
    }

    pub fn init_defaults(&mut self) {
        self.status_msg.set("Tap to speak");
    }

    pub fn is_locked(&self, now: u32) -> bool {
        self.sending
            || self
                .lock_until
                .is_some_and(|until| (now.wrapping_sub(until) as i32) < 0)
    }

    pub fn begin_send(&mut self, now: u32) {
        self.sending = true;
        self.lock_until = Some(now.wrapping_add(DEBOUNCE_MS));
        self.send_deadline = Some(now.wrapping_add(SEND_TIMEOUT_MS));
    }

    pub fn start_recording(&mut self, now: u32) {
        self.voice_phase = VoicePhase::Recording;
        self.show_result = false;
        self.draft = None;
        self.rec_started_at = now;
        self.rec_elapsed_sec = 0;
        self.rec_peak_pending = 0;
        self.voice_bars = [VOICE_BAR_MIN_H as u8; VOICE_BARS];
        self.voice_next_sample_at = now.wrapping_add(VOICE_SAMPLE_MS);
        self.lock_until = Some(now.wrapping_add(DEBOUNCE_MS));
        self.transcribe_deadline = None;
    }

    pub fn start_transcribing(&mut self, now: u32) {
        self.voice_phase = VoicePhase::Transcribing;
        self.rec_peak_pending = 0;
        self.voice_bars = [VOICE_BAR_MIN_H as u8; VOICE_BARS];
        self.lock_until = Some(now.wrapping_add(DEBOUNCE_MS));
        self.transcribe_deadline = Some(now.wrapping_add(TRANSCRIBE_TIMEOUT_MS));
    }

    pub fn cancel_voice(&mut self) {
        self.voice_phase = VoicePhase::Idle;
        self.draft = None;
        self.rec_peak_pending = 0;
        self.rec_elapsed_sec = 0;
        self.voice_bars = [VOICE_BAR_MIN_H as u8; VOICE_BARS];
        self.transcribe_deadline = None;
        self.sending = false;
        self.send_deadline = None;
    }

    pub fn open_result(&mut self, now: u32) {
        if !self.result_text.is_empty() {
            self.show_result = true;
            let total = count_words(self.result_text.as_str()).max(1);
            self.res_total_words = total;
            self.res_words_shown = 1;
            self.res_started_at = now;
            self.res_next_at = now.wrapping_add(STREAM_WORD_GAP_MS);
            self.res_opa = 170;
        }
    }

    pub fn close_result(&mut self) {
        self.show_result = false;
    }

    /// Accumulate peak level while recording; returns true if the 70 ms Kokonut waveform or MM:SS timer updated.
    pub fn record_level(&mut self, now: u32, level_raw: i32) -> bool {
        if self.voice_phase != VoicePhase::Recording {
            return false;
        }
        self.rec_peak_pending = self.rec_peak_pending.max(level_raw);
        let mut changed = false;

        let sec = (now.wrapping_sub(self.rec_started_at) / 1000).min(99) as u8;
        if sec != self.rec_elapsed_sec {
            self.rec_elapsed_sec = sec;
            changed = true;
        }

        if (now.wrapping_sub(self.voice_next_sample_at) as i32) >= 0 {
            let peak = core::mem::take(&mut self.rec_peak_pending);
            let h = if peak <= 60 {
                VOICE_BAR_MIN_H
            } else {
                let scaled =
                    VOICE_BAR_MIN_H + (peak * (VOICE_BAR_MAX_H - VOICE_BAR_MIN_H) / 4000);
                scaled.clamp(VOICE_BAR_MIN_H, VOICE_BAR_MAX_H)
            } as u8;
            for i in 0..(VOICE_BARS - 1) {
                self.voice_bars[i] = self.voice_bars[i + 1];
            }
            self.voice_bars[VOICE_BARS - 1] = h;
            self.voice_next_sample_at = now.wrapping_add(VOICE_SAMPLE_MS);
            changed = true;
        }
        changed
    }

    /// Drive active animations (Matrix dot loader when Running; Streaming text on Draft/Result) & deadlines.
    pub fn tick(&mut self, now: u32) -> bool {
        let mut changed = false;
        if let Some(until) = self.lock_until {
            if (now.wrapping_sub(until) as i32) >= 0 {
                self.lock_until = None;
            }
        }
        if let Some(deadline) = self.send_deadline {
            if (now.wrapping_sub(deadline) as i32) >= 0 {
                self.send_deadline = None;
                if self.sending {
                    self.sending = false;
                    changed = true;
                }
            }
        }
        if let Some(deadline) = self.transcribe_deadline {
            if (now.wrapping_sub(deadline) as i32) >= 0 {
                self.transcribe_deadline = None;
                if self.voice_phase == VoicePhase::Transcribing {
                    self.voice_phase = VoicePhase::Idle;
                    self.status_msg.set("STT timed out");
                    changed = true;
                }
            }
        }

        // 1. Matrix dot loader tick when Running View is visible
        if self.pending.is_none()
            && self.voice_phase == VoicePhase::Idle
            && !self.show_result
            && self.agent_state == AgentState::Running
            && (now.wrapping_sub(self.matrix_next_at) as i32) >= 0
        {
            self.matrix_phase_ms = now % MATRIX_CYCLE_MS;
            self.matrix_next_at = now.wrapping_add(MATRIX_FRAME_MS);
            changed = true;
        }

        // 2. Streaming text reveal tick on Prompt Review
        if self.pending.is_none()
            && self.voice_phase == VoicePhase::Review
            && self.draft.is_some()
            && !self.sending
            && (self.stream_words_shown < self.stream_total_words || self.stream_opa < 255)
            && (now.wrapping_sub(self.stream_next_at) as i32) >= 0
        {
            if self.stream_words_shown < self.stream_total_words {
                self.stream_words_shown += 1;
            }
            let elapsed = now.wrapping_sub(self.stream_started_at);
            let opa = (165 + (elapsed * 90 / STREAM_WORD_DUR_MS)).clamp(165, 255) as u8;
            self.stream_opa = opa;
            self.stream_next_at = now.wrapping_add(STREAM_WORD_GAP_MS);
            changed = true;
        }

        // 3. Streaming text reveal tick on Result View
        if self.pending.is_none()
            && self.voice_phase == VoicePhase::Idle
            && self.show_result
            && !self.result_text.is_empty()
            && (self.res_words_shown < self.res_total_words || self.res_opa < 255)
            && (now.wrapping_sub(self.res_next_at) as i32) >= 0
        {
            if self.res_words_shown < self.res_total_words {
                self.res_words_shown += 1;
            }
            let elapsed = now.wrapping_sub(self.res_started_at);
            let opa = (165 + (elapsed * 90 / STREAM_WORD_DUR_MS)).clamp(165, 255) as u8;
            self.res_opa = opa;
            self.res_next_at = now.wrapping_add(STREAM_WORD_GAP_MS);
            changed = true;
        }

        changed
    }

    pub fn needs_fast_tick(&self) -> bool {
        if self.voice_phase == VoicePhase::Recording {
            return true;
        }
        if self.pending.is_none()
            && self.voice_phase == VoicePhase::Idle
            && !self.show_result
            && self.agent_state == AgentState::Running
        {
            return true;
        }
        if self.pending.is_none()
            && self.voice_phase == VoicePhase::Review
            && self.draft.is_some()
            && (self.stream_words_shown < self.stream_total_words || self.stream_opa < 255)
        {
            return true;
        }
        if self.pending.is_none()
            && self.voice_phase == VoicePhase::Idle
            && self.show_result
            && !self.result_text.is_empty()
            && (self.res_words_shown < self.res_total_words || self.res_opa < 255)
        {
            return true;
        }
        false
    }

    pub fn apply_host_msg(&mut self, msg: HostMsg, now: u32) -> ApplyFx {
        self.connected = true;
        match msg {
            HostMsg::Status { state, msg } => {
                self.agent_state = state;
                self.status_msg = msg;
                self.sending = false;
                self.send_deadline = None;
                if self.voice_phase == VoicePhase::Transcribing {
                    self.voice_phase = VoicePhase::Idle;
                    self.transcribe_deadline = None;
                }
                if state == AgentState::Running {
                    self.show_result = false;
                    self.matrix_phase_ms = now % MATRIX_CYCLE_MS;
                    self.matrix_next_at = now.wrapping_add(MATRIX_FRAME_MS);
                }
                ApplyFx {
                    changed: true,
                    wake_and_buzz: false,
                }
            }
            HostMsg::Perm { id, tool, msg } => {
                let is_new = self
                    .pending
                    .as_ref()
                    .is_none_or(|cur| cur.id.as_str() != id.as_str());
                self.pending = Some(PendingApproval { id, tool, msg });
                self.sending = false;
                self.send_deadline = None;
                ApplyFx {
                    changed: true,
                    wake_and_buzz: is_new,
                }
            }
            HostMsg::Clear { id } => {
                let matches = self
                    .pending
                    .as_ref()
                    .is_some_and(|cur| id.is_empty() || cur.id.as_str() == id.as_str());
                if matches {
                    self.pending = None;
                }
                self.sending = false;
                self.send_deadline = None;
                ApplyFx {
                    changed: true,
                    wake_and_buzz: false,
                }
            }
            HostMsg::Draft { id, msg } => {
                let total = count_words(msg.as_str()).max(1);
                self.draft = Some(DraftPrompt { id, msg });
                self.voice_phase = VoicePhase::Review;
                self.show_result = false;
                self.transcribe_deadline = None;
                self.sending = false;
                self.send_deadline = None;
                self.stream_total_words = total;
                self.stream_words_shown = 1;
                self.stream_started_at = now;
                self.stream_next_at = now.wrapping_add(STREAM_WORD_GAP_MS);
                self.stream_opa = 170;
                ApplyFx {
                    changed: true,
                    wake_and_buzz: false,
                }
            }
            HostMsg::DraftClear { id } => {
                let matches = self
                    .draft
                    .as_ref()
                    .is_some_and(|cur| id.is_empty() || cur.id.as_str() == id.as_str());
                if matches {
                    self.draft = None;
                    if self.voice_phase == VoicePhase::Review {
                        self.voice_phase = VoicePhase::Idle;
                    }
                }
                self.sending = false;
                self.send_deadline = None;
                ApplyFx {
                    changed: true,
                    wake_and_buzz: false,
                }
            }
            HostMsg::Result { idx, total, chunk } => {
                if idx == 0 {
                    self.result_text.clear();
                }
                self.result_text.append(chunk.as_str());
                if idx.saturating_add(1) >= total && !self.result_text.is_empty() {
                    self.open_result(now);
                    ApplyFx {
                        changed: true,
                        wake_and_buzz: true,
                    }
                } else {
                    ApplyFx {
                        changed: false,
                        wake_and_buzz: false,
                    }
                }
            }
        }
    }

    pub fn running_display_text(&self) -> &str {
        if self.sending {
            "Aborting..."
        } else if self.status_msg.is_empty() {
            "Processing..."
        } else {
            self.status_msg.as_str()
        }
    }

    pub fn voice_caption_text(&self) -> &str {
        match self.voice_phase {
            VoicePhase::Recording => "Listening...",
            VoicePhase::Transcribing => "Transcribing...",
            _ => {
                if !self.connected {
                    "Waiting for PC..."
                } else if self.agent_state == AgentState::Error && !self.status_msg.is_empty() {
                    self.status_msg.as_str()
                } else {
                    "Tap to speak"
                }
            }
        }
    }

    pub fn approval_display_text(&self) -> &str {
        if self.sending {
            "Sending..."
        } else if let Some(p) = &self.pending {
            if p.msg.is_empty() {
                "Approve tool action?"
            } else {
                p.msg.as_str()
            }
        } else {
            ""
        }
    }

    pub fn draft_display_text(&self) -> &str {
        if self.sending {
            "Sending..."
        } else if let Some(d) = &self.draft {
            let txt = d.msg.as_str();
            if txt.is_empty() {
                "(Empty prompt)"
            } else {
                words_prefix(txt, self.stream_words_shown)
            }
        } else {
            ""
        }
    }

    pub fn result_display_text(&self) -> &str {
        if self.result_text.is_empty() {
            ""
        } else {
            words_prefix(self.result_text.as_str(), self.res_words_shown)
        }
    }
}

fn fnv1a(bytes: &[u8], mut h: u32) -> u32 {
    for &b in bytes {
        h ^= b as u32;
        h = h.wrapping_mul(16_777_619);
    }
    h
}

pub struct Screen {
    // 1. Default Home: Kokonut UI ai-voice
    voice_view: Obj,
    conn_dot: Obj,
    voice_circle_btn: Obj,
    mic_glyph_group: Obj,
    stop_square: Obj,
    rec_dot: Obj,
    voice_time_label: Obj,
    voice_bars: [Obj; VOICE_BARS],
    voice_caption_label: Obj,
    voice_result_btn: Obj,
    voice_rec_row: Obj,
    voice_cancel_btn: Obj,
    voice_send_btn: Obj,

    // 2. Running View: transitions.dev 4x4 Matrix dot loader
    running_view: Obj,
    matrix_dots: [Obj; MATRIX_DOTS],
    running_msg_label: Obj,
    abort_btn: Obj,
    abort_label: Obj,

    // 3. Prompt Review View (Streaming Text)
    draft_view: Obj,
    draft_msg_label: Obj,
    draft_del_btn: Obj,
    draft_send_btn: Obj,

    // 4. Plain-Text Crown-Scrollable Result View
    result_view: Obj,
    result_card: Obj,
    result_msg_label: Obj,
    result_back_btn: Obj,
    result_mic_btn: Obj,

    // 5. Approval View
    approval_view: Obj,
    tool_label: Obj,
    perm_msg_label: Obj,
    reject_btn: Obj,
    approve_btn: Obj,

    last_hash: u32,
    last_dot_colors: [i32; MATRIX_DOTS],
    last_bar_heights: [u8; VOICE_BARS],
    last_bars_active: bool,
    last_draft_opa: u8,
    last_res_opa: u8,
    last_res_label_h: i32,
    last_knob_on_result: bool,
}

fn style_transparent_container(b: &mut Batch, obj: Obj) -> Result<(), LvError> {
    for p in [
        Prop::PadTop,
        Prop::PadBottom,
        Prop::PadLeft,
        Prop::PadRight,
        Prop::BorderWidth,
        Prop::Radius,
        Prop::BgOpa,
    ] {
        b.style(obj, p, 0, 0)?;
    }
    b.flags(obj, &[], &[Flag::Scrollable])
}

fn style_pill_btn(
    b: &mut Batch,
    btn: Obj,
    bg: i32,
    pressed: i32,
    border: i32,
    border_w: i32,
) -> Result<(), LvError> {
    b.style(btn, Prop::BgColor, 0, bg)?;
    b.style(btn, Prop::BgColor, stock::PRESSED, pressed)?;
    b.style(btn, Prop::BgOpa, 0, 255)?;
    b.style(btn, Prop::Radius, 0, stock::CIRCLE)?;
    b.style(btn, Prop::BorderColor, 0, border)?;
    b.style(btn, Prop::BorderWidth, 0, border_w)?;
    b.flags(btn, &[], &[Flag::Scrollable])?;
    b.events(btn, &[Ev::Clicked])
}

/// Format elapsed seconds as `MM:SS` (matching Kokonut UI `ai-voice` timer).
fn format_mm_ss(sec: u8, buf: &mut [u8; 8]) -> &str {
    let mins = (sec / 60).min(99);
    let secs = sec % 60;
    buf[0] = b'0' + (mins / 10);
    buf[1] = b'0' + (mins % 10);
    buf[2] = b':';
    buf[3] = b'0' + (secs / 10);
    buf[4] = b'0' + (secs % 10);
    core::str::from_utf8(&buf[..5]).unwrap_or("00:00")
}

impl Screen {
    /// Open stock system font (slot 0) and smaller font (slot 1) in a dedicated batch.
    pub fn fonts(b: &mut Batch) -> Result<(), LvError> {
        stock::font(b)?;
        b.font(SMALL_FONT, StockFont::F28R)
    }

    /// Build all 5 views, flushing safely before the 2 KiB batch buffer fills.
    pub fn build(
        b: &mut Batch,
        flush: &mut impl FnMut(&mut Batch) -> Result<(), LvError>,
    ) -> Result<Self, LvError> {
        stock::theme(b)?;

        // --- 1. Default Home: Kokonut UI ai-voice ---
        let voice_view = b.create(Class::Obj, ROOT)?;
        b.size(voice_view, stock::SCREEN, stock::SCREEN)?;
        b.align(voice_view, Align::Center, 0, 0)?;
        style_transparent_container(b, voice_view)?;

        // Minimal 8x8 connection indicator dot at top
        let conn_dot = b.create(Class::Obj, voice_view)?;
        b.size(conn_dot, 8, 8)?;
        b.align(conn_dot, Align::TopMid, 0, CONN_DOT_Y)?;
        b.style(conn_dot, Prop::BgColor, 0, COLOR_AMBER)?;
        b.style(conn_dot, Prop::BgOpa, 0, 255)?;
        b.style(conn_dot, Prop::Radius, 0, stock::CIRCLE)?;
        b.style(conn_dot, Prop::BorderWidth, 0, 0)?;
        b.flags(conn_dot, &[], &[Flag::Scrollable, Flag::Clickable])?;

        // Kokonut UI hero circular voice button (108x108)
        let voice_circle_btn = b.create(Class::Btn, voice_view)?;
        b.size(voice_circle_btn, VOICE_CIRCLE_SIZE, VOICE_CIRCLE_SIZE)?;
        b.align(voice_circle_btn, Align::TopMid, 0, VOICE_CIRCLE_Y)?;
        style_pill_btn(
            b,
            voice_circle_btn,
            COLOR_SURFACE_PILL,
            COLOR_SURFACE_PRESSED,
            COLOR_BORDER_RING,
            2,
        )?;

        // Clean vector Mic glyph inside the circle (capsule + cradle + stem + base)
        let mic_glyph_group = b.create(Class::Obj, voice_circle_btn)?;
        b.size(mic_glyph_group, 44, 52)?;
        b.align(mic_glyph_group, Align::Center, 0, 0)?;
        style_transparent_container(b, mic_glyph_group)?;
        b.flags(mic_glyph_group, &[], &[Flag::Clickable])?;

        let mic_cap = b.create(Class::Obj, mic_glyph_group)?;
        b.size(mic_cap, 18, 28)?;
        b.align(mic_cap, Align::TopMid, 0, 2)?;
        b.style(mic_cap, Prop::BgColor, 0, COLOR_TEXT_PRIMARY)?;
        b.style(mic_cap, Prop::BgOpa, 0, 255)?;
        b.style(mic_cap, Prop::Radius, 0, stock::CIRCLE)?;
        b.style(mic_cap, Prop::BorderWidth, 0, 0)?;
        b.flags(mic_cap, &[], &[Flag::Scrollable, Flag::Clickable])?;

        let mic_cradle = b.create(Class::Obj, mic_glyph_group)?;
        b.size(mic_cradle, 30, 14)?;
        b.align(mic_cradle, Align::TopMid, 0, 22)?;
        b.style(mic_cradle, Prop::BgOpa, 0, 0)?;
        b.style(mic_cradle, Prop::BorderColor, 0, COLOR_TEXT_PRIMARY)?;
        b.style(mic_cradle, Prop::BorderWidth, 0, 3)?;
        b.style(mic_cradle, Prop::Radius, 0, 10)?;
        b.flags(mic_cradle, &[], &[Flag::Scrollable, Flag::Clickable])?;

        let mic_stem = b.create(Class::Obj, mic_glyph_group)?;
        b.size(mic_stem, 4, 10)?;
        b.align(mic_stem, Align::TopMid, 0, 35)?;
        b.style(mic_stem, Prop::BgColor, 0, COLOR_TEXT_PRIMARY)?;
        b.style(mic_stem, Prop::BgOpa, 0, 255)?;
        b.style(mic_stem, Prop::BorderWidth, 0, 0)?;
        b.flags(mic_stem, &[], &[Flag::Scrollable, Flag::Clickable])?;

        let mic_base = b.create(Class::Obj, mic_glyph_group)?;
        b.size(mic_base, 20, 4)?;
        b.align(mic_base, Align::TopMid, 0, 44)?;
        b.style(mic_base, Prop::BgColor, 0, COLOR_TEXT_PRIMARY)?;
        b.style(mic_base, Prop::BgOpa, 0, 255)?;
        b.style(mic_base, Prop::Radius, 0, stock::CIRCLE)?;
        b.style(mic_base, Prop::BorderWidth, 0, 0)?;
        b.flags(mic_base, &[], &[Flag::Scrollable, Flag::Clickable])?;

        // Kokonut UI red rounded square stop glyph (shown while recording)
        let stop_square = b.create(Class::Obj, voice_circle_btn)?;
        b.size(stop_square, 32, 32)?;
        b.align(stop_square, Align::Center, 0, 0)?;
        b.style(stop_square, Prop::BgColor, 0, COLOR_REC_RED)?;
        b.style(stop_square, Prop::BgOpa, 0, 255)?;
        b.style(stop_square, Prop::Radius, 0, 8)?;
        b.style(stop_square, Prop::BorderWidth, 0, 0)?;
        b.flags(
            stop_square,
            &[Flag::Hidden],
            &[Flag::Scrollable, Flag::Clickable],
        )?;

        flush(b)?;

        // Centered timer row: red REC lamp dot + `00:00`
        let timer_row = b.create(Class::Obj, voice_view)?;
        b.size(timer_row, 160, 38)?;
        b.align(timer_row, Align::TopMid, 0, VOICE_TIMER_Y)?;
        style_transparent_container(b, timer_row)?;
        b.style(timer_row, Prop::PadColumn, 0, 8)?;
        b.flex(
            timer_row,
            Flow::Row,
            FlexAlign::Center,
            FlexAlign::Center,
            FlexAlign::Center,
        )?;

        let rec_dot = b.create(Class::Obj, timer_row)?;
        b.size(rec_dot, 8, 8)?;
        b.style(rec_dot, Prop::BgColor, 0, COLOR_REC_RED)?;
        b.style(rec_dot, Prop::BgOpa, 0, 255)?;
        b.style(rec_dot, Prop::Radius, 0, stock::CIRCLE)?;
        b.style(rec_dot, Prop::BorderWidth, 0, 0)?;
        b.flags(
            rec_dot,
            &[Flag::Hidden],
            &[Flag::Scrollable, Flag::Clickable],
        )?;

        let voice_time_label = b.create(Class::Label, timer_row)?;
        b.style(voice_time_label, Prop::TextColor, 0, COLOR_TEXT_DIM)?;
        b.text(voice_time_label, "00:00")?;

        // Centered 20-bar Kokonut waveform strip
        let wave_strip = b.create(Class::Obj, voice_view)?;
        b.size(wave_strip, VOICE_WAVE_W, VOICE_WAVE_H)?;
        b.align(wave_strip, Align::TopMid, 0, VOICE_WAVE_Y)?;
        style_transparent_container(b, wave_strip)?;
        b.style(wave_strip, Prop::PadColumn, 0, VOICE_BAR_GAP)?;
        b.flex(
            wave_strip,
            Flow::Row,
            FlexAlign::Center,
            FlexAlign::Center,
            FlexAlign::Center,
        )?;

        flush(b)?;

        let mut voice_bars = [ROOT; VOICE_BARS];
        for (i, slot) in voice_bars.iter_mut().enumerate() {
            let bar = b.create(Class::Obj, wave_strip)?;
            b.size(bar, VOICE_BAR_W, VOICE_BAR_MIN_H)?;
            let opa = if i < 2 || i >= VOICE_BARS - 2 {
                110
            } else if i < 4 || i >= VOICE_BARS - 4 {
                185
            } else {
                255
            };
            b.style(bar, Prop::BgColor, 0, COLOR_TEXT_DIM)?;
            b.style(bar, Prop::BgOpa, 0, opa)?;
            b.style(bar, Prop::Radius, 0, stock::CIRCLE)?;
            b.style(bar, Prop::BorderWidth, 0, 0)?;
            b.flags(bar, &[], &[Flag::Scrollable, Flag::Clickable])?;
            *slot = bar;
            if b.bytes().len() > BUF - 300 {
                flush(b)?;
            }
        }
        flush(b)?;

        // Idle caption ("Tap to speak" / "Transcribing...") + optional subtle "Result" pill
        let voice_caption_label = b.create(Class::Label, voice_view)?;
        b.size(voice_caption_label, 310, 34)?;
        b.align(voice_caption_label, Align::TopMid, 0, VOICE_CAPTION_Y)?;
        b.style(voice_caption_label, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(voice_caption_label, Prop::TextAlign, 0, 2)?;
        b.style(voice_caption_label, Prop::TextColor, 0, COLOR_TEXT_MUTED)?;
        b.text(voice_caption_label, "Tap to speak")?;

        let voice_result_btn = b.create(Class::Btn, voice_view)?;
        b.size(voice_result_btn, VOICE_RESULT_BTN_W, VOICE_RESULT_BTN_H)?;
        b.align(voice_result_btn, Align::TopMid, 0, VOICE_RESULT_BTN_Y)?;
        style_pill_btn(
            b,
            voice_result_btn,
            COLOR_SURFACE_PILL,
            COLOR_SURFACE_PRESSED,
            COLOR_BORDER_DARK,
            2,
        )?;
        b.flags(voice_result_btn, &[Flag::Hidden], &[])?;
        let voice_result_label = b.create(Class::Label, voice_result_btn)?;
        b.align(voice_result_label, Align::Center, 0, 0)?;
        b.style(voice_result_label, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(voice_result_label, Prop::TextColor, 0, COLOR_EMERALD)?;
        b.text(voice_result_label, "Result")?;

        // Recording action row: Stop (cancel) + Send (transcribe)
        let voice_rec_row = b.create(Class::Obj, voice_view)?;
        b.size(
            voice_rec_row,
            SMALL_BTN_W * 2 + SMALL_BTN_GAP,
            SMALL_BTN_H,
        )?;
        b.align(voice_rec_row, Align::TopMid, 0, VOICE_ROW_Y)?;
        style_transparent_container(b, voice_rec_row)?;
        b.style(voice_rec_row, Prop::PadColumn, 0, SMALL_BTN_GAP)?;
        b.flex(
            voice_rec_row,
            Flow::Row,
            FlexAlign::Center,
            FlexAlign::Center,
            FlexAlign::Center,
        )?;
        b.flags(voice_rec_row, &[Flag::Hidden], &[])?;

        let voice_cancel_btn = b.create(Class::Btn, voice_rec_row)?;
        b.size(voice_cancel_btn, SMALL_BTN_W, SMALL_BTN_H)?;
        style_pill_btn(
            b,
            voice_cancel_btn,
            COLOR_SURFACE_PILL,
            COLOR_SURFACE_PRESSED,
            COLOR_BORDER_DARK,
            2,
        )?;
        let voice_cancel_label = b.create(Class::Label, voice_cancel_btn)?;
        b.align(voice_cancel_label, Align::Center, 0, 0)?;
        b.style(voice_cancel_label, Prop::TextColor, 0, COLOR_TEXT_MUTED)?;
        b.text(voice_cancel_label, "Stop")?;

        let voice_send_btn = b.create(Class::Btn, voice_rec_row)?;
        b.size(voice_send_btn, SMALL_BTN_W, SMALL_BTN_H)?;
        style_pill_btn(
            b,
            voice_send_btn,
            COLOR_PRIMARY_BG,
            COLOR_PRIMARY_PRESSED,
            COLOR_PRIMARY_BG,
            0,
        )?;
        let voice_send_label = b.create(Class::Label, voice_send_btn)?;
        b.align(voice_send_label, Align::Center, 0, 0)?;
        b.style(voice_send_label, Prop::TextColor, 0, COLOR_PRIMARY_TEXT)?;
        b.text(voice_send_label, "Send")?;

        flush(b)?;

        // --- 2. Running View: transitions.dev 4x4 Matrix Dot Loader ---
        let running_view = b.create(Class::Obj, ROOT)?;
        b.size(running_view, stock::SCREEN, stock::SCREEN)?;
        b.align(running_view, Align::Center, 0, 0)?;
        style_transparent_container(b, running_view)?;
        b.flags(running_view, &[Flag::Hidden], &[])?;

        let run_card = b.create(Class::Obj, running_view)?;
        b.size(run_card, RUN_CARD_W, RUN_CARD_H)?;
        b.align(run_card, Align::TopMid, 0, RUN_CARD_Y)?;
        b.style(run_card, Prop::BgColor, 0, COLOR_SURFACE_DARK)?;
        b.style(run_card, Prop::BgOpa, 0, 255)?;
        b.style(run_card, Prop::Radius, 0, 32)?;
        b.style(run_card, Prop::BorderColor, 0, COLOR_BORDER_DARK)?;
        b.style(run_card, Prop::BorderWidth, 0, 2)?;
        b.flags(run_card, &[], &[Flag::Scrollable, Flag::Clickable])?;

        let matrix_box = b.create(Class::Obj, run_card)?;
        b.size(matrix_box, MATRIX_GRID_SIZE, MATRIX_GRID_SIZE)?;
        b.align(matrix_box, Align::TopMid, 0, 26)?;
        style_transparent_container(b, matrix_box)?;
        b.flags(matrix_box, &[], &[Flag::Clickable])?;

        flush(b)?;

        let mut matrix_dots = [ROOT; MATRIX_DOTS];
        for (idx, dot) in matrix_dots.iter_mut().enumerate() {
            let col = (idx % 4) as i16;
            let row = (idx / 4) as i16;
            let d = b.create(Class::Obj, matrix_box)?;
            b.size(d, MATRIX_DOT_SIZE, MATRIX_DOT_SIZE)?;
            b.align(
                d,
                Align::TopLeft,
                col * (MATRIX_DOT_SIZE + MATRIX_DOT_GAP) as i16,
                row * (MATRIX_DOT_SIZE + MATRIX_DOT_GAP) as i16,
            )?;
            b.style(d, Prop::BgColor, 0, matrix_dot_color(0, idx))?;
            b.style(d, Prop::BgOpa, 0, 255)?;
            b.style(d, Prop::Radius, 0, 2)?;
            b.style(d, Prop::BorderWidth, 0, 0)?;
            b.flags(d, &[], &[Flag::Scrollable, Flag::Clickable])?;
            *dot = d;
            if b.bytes().len() > BUF - 300 {
                flush(b)?;
            }
        }
        flush(b)?;

        let running_msg_label = b.create(Class::Label, run_card)?;
        b.size(running_msg_label, RUN_CARD_W - 36, 62)?;
        b.align(running_msg_label, Align::BottomMid, 0, -20)?;
        b.style(running_msg_label, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(running_msg_label, Prop::TextAlign, 0, 2)?;
        b.style(running_msg_label, Prop::TextColor, 0, COLOR_TEXT_PRIMARY)?;
        b.long_mode(running_msg_label, LongMode::Wrap)?;
        b.text(running_msg_label, "Thinking...")?;

        let abort_btn = b.create(Class::Btn, running_view)?;
        b.size(abort_btn, RUN_ABORT_W, RUN_ABORT_H)?;
        b.align(abort_btn, Align::TopMid, 0, RUN_ABORT_Y)?;
        style_pill_btn(
            b,
            abort_btn,
            COLOR_DANGER_BG,
            COLOR_DANGER_PRESSED,
            COLOR_DANGER_ACCENT,
            2,
        )?;
        let abort_label = b.create(Class::Label, abort_btn)?;
        b.align(abort_label, Align::Center, 0, 0)?;
        b.style(abort_label, Prop::TextColor, 0, COLOR_DANGER_ACCENT)?;
        b.text(abort_label, "Abort")?;

        flush(b)?;

        // --- 3. Prompt Review View (Streaming Text) ---
        let draft_view = b.create(Class::Obj, ROOT)?;
        b.size(draft_view, stock::SCREEN, stock::SCREEN)?;
        b.align(draft_view, Align::Center, 0, 0)?;
        style_transparent_container(b, draft_view)?;
        b.flags(draft_view, &[Flag::Hidden], &[])?;

        let draft_header = b.create(Class::Label, draft_view)?;
        b.size(draft_header, 280, 30)?;
        b.align(draft_header, Align::TopMid, 0, DRAFT_HEADER_Y)?;
        b.style(draft_header, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(draft_header, Prop::TextAlign, 0, 2)?;
        b.style(draft_header, Prop::TextColor, 0, COLOR_TEXT_MUTED)?;
        b.text(draft_header, "VOICE PROMPT")?;

        let draft_card = b.create(Class::Obj, draft_view)?;
        b.size(draft_card, DRAFT_CARD_W, DRAFT_CARD_H)?;
        b.align(draft_card, Align::TopMid, 0, DRAFT_CARD_Y)?;
        b.style(draft_card, Prop::BgColor, 0, COLOR_SURFACE_DARK)?;
        b.style(draft_card, Prop::BgOpa, 0, 255)?;
        b.style(draft_card, Prop::Radius, 0, 28)?;
        b.style(draft_card, Prop::BorderColor, 0, COLOR_BORDER_DARK)?;
        b.style(draft_card, Prop::BorderWidth, 0, 2)?;
        b.flags(draft_card, &[], &[Flag::Scrollable, Flag::Clickable])?;

        let draft_msg_label = b.create(Class::Label, draft_card)?;
        b.size(draft_msg_label, DRAFT_CARD_W - 32, DRAFT_CARD_H - 22)?;
        b.align(draft_msg_label, Align::Center, 0, 0)?;
        b.style(draft_msg_label, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(draft_msg_label, Prop::TextAlign, 0, 2)?;
        b.style(draft_msg_label, Prop::TextColor, 0, COLOR_TEXT_PRIMARY)?;
        b.long_mode(draft_msg_label, LongMode::Wrap)?;
        b.text(draft_msg_label, "")?;
        flush(b)?;

        let draft_row = b.create(Class::Obj, draft_view)?;
        b.size(draft_row, APPR_BTN_W * 2 + APPR_BTN_GAP, APPR_BTN_H)?;
        b.align(draft_row, Align::TopMid, 0, DRAFT_ROW_Y)?;
        style_transparent_container(b, draft_row)?;
        b.style(draft_row, Prop::PadColumn, 0, APPR_BTN_GAP)?;
        b.flex(
            draft_row,
            Flow::Row,
            FlexAlign::Center,
            FlexAlign::Center,
            FlexAlign::Center,
        )?;

        let draft_del_btn = b.create(Class::Btn, draft_row)?;
        b.size(draft_del_btn, APPR_BTN_W, APPR_BTN_H)?;
        style_pill_btn(
            b,
            draft_del_btn,
            COLOR_SURFACE_PILL,
            COLOR_SURFACE_PRESSED,
            COLOR_BORDER_DARK,
            2,
        )?;
        let draft_del_label = b.create(Class::Label, draft_del_btn)?;
        b.align(draft_del_label, Align::Center, 0, 0)?;
        b.style(draft_del_label, Prop::TextColor, 0, COLOR_DANGER_ACCENT)?;
        b.text(draft_del_label, "Delete")?;

        let draft_send_btn = b.create(Class::Btn, draft_row)?;
        b.size(draft_send_btn, APPR_BTN_W, APPR_BTN_H)?;
        style_pill_btn(
            b,
            draft_send_btn,
            COLOR_PRIMARY_BG,
            COLOR_PRIMARY_PRESSED,
            COLOR_PRIMARY_BG,
            0,
        )?;
        let draft_send_label = b.create(Class::Label, draft_send_btn)?;
        b.align(draft_send_label, Align::Center, 0, 0)?;
        b.style(draft_send_label, Prop::TextColor, 0, COLOR_PRIMARY_TEXT)?;
        b.text(draft_send_label, "Send")?;

        flush(b)?;

        // --- 4. Crown-Scrollable Plain-Text Result View ---
        let result_view = b.create(Class::Obj, ROOT)?;
        b.size(result_view, stock::SCREEN, stock::SCREEN)?;
        b.align(result_view, Align::Center, 0, 0)?;
        style_transparent_container(b, result_view)?;
        b.flags(result_view, &[Flag::Hidden], &[])?;

        let result_header = b.create(Class::Label, result_view)?;
        b.size(result_header, 240, 28)?;
        b.align(result_header, Align::TopMid, 0, RESULT_HEADER_Y)?;
        b.style(result_header, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(result_header, Prop::TextAlign, 0, 2)?;
        b.style(result_header, Prop::TextColor, 0, COLOR_EMERALD)?;
        b.text(result_header, "RESULT")?;

        let result_card = b.create(Class::Obj, result_view)?;
        b.size(result_card, RESULT_CARD_W, RESULT_CARD_H)?;
        b.align(result_card, Align::TopMid, 0, RESULT_CARD_Y)?;
        b.style(result_card, Prop::BgColor, 0, COLOR_SURFACE_DARK)?;
        b.style(result_card, Prop::BgOpa, 0, 255)?;
        b.style(result_card, Prop::Radius, 0, 28)?;
        b.style(result_card, Prop::BorderColor, 0, COLOR_BORDER_DARK)?;
        b.style(result_card, Prop::BorderWidth, 0, 2)?;
        b.style(result_card, Prop::PadTop, 0, 14)?;
        b.style(result_card, Prop::PadBottom, 0, 24)?;
        b.style(result_card, Prop::PadLeft, 0, 18)?;
        b.style(result_card, Prop::PadRight, 0, 22)?;
        b.flags(
            result_card,
            &[Flag::Scrollable, Flag::ScrollMomentum, Flag::ScrollElastic],
            &[Flag::Clickable],
        )?;
        // Attach the native CMF Watch Pro 2 round scroll bar to `result_card`
        let _result_scroll_bar = b.scroll_bar(result_card)?;

        let result_msg_label = b.create(Class::Label, result_card)?;
        b.size(result_msg_label, RESULT_CARD_W - 44, 240)?;
        b.align(result_msg_label, Align::TopLeft, 0, 0)?;
        b.style(result_msg_label, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(result_msg_label, Prop::TextAlign, 0, 0)?; // Left-aligned plain text for easy reading
        b.style(result_msg_label, Prop::TextColor, 0, COLOR_TEXT_PRIMARY)?;
        b.long_mode(result_msg_label, LongMode::Wrap)?;
        b.text(result_msg_label, "")?;
        flush(b)?;

        let result_row = b.create(Class::Obj, result_view)?;
        b.size(
            result_row,
            RESULT_BTN_W * 2 + SMALL_BTN_GAP,
            RESULT_BTN_H,
        )?;
        b.align(result_row, Align::TopMid, 0, RESULT_ROW_Y)?;
        style_transparent_container(b, result_row)?;
        b.style(result_row, Prop::PadColumn, 0, SMALL_BTN_GAP)?;
        b.flex(
            result_row,
            Flow::Row,
            FlexAlign::Center,
            FlexAlign::Center,
            FlexAlign::Center,
        )?;

        let result_back_btn = b.create(Class::Btn, result_row)?;
        b.size(result_back_btn, RESULT_BTN_W, RESULT_BTN_H)?;
        style_pill_btn(
            b,
            result_back_btn,
            COLOR_SURFACE_PILL,
            COLOR_SURFACE_PRESSED,
            COLOR_BORDER_DARK,
            2,
        )?;
        let result_back_label = b.create(Class::Label, result_back_btn)?;
        b.align(result_back_label, Align::Center, 0, 0)?;
        b.style(result_back_label, Prop::TextColor, 0, COLOR_TEXT_PRIMARY)?;
        b.text(result_back_label, "Back")?;

        let result_mic_btn = b.create(Class::Btn, result_row)?;
        b.size(result_mic_btn, RESULT_BTN_W, RESULT_BTN_H)?;
        style_pill_btn(
            b,
            result_mic_btn,
            COLOR_PRIMARY_BG,
            COLOR_PRIMARY_PRESSED,
            COLOR_PRIMARY_BG,
            0,
        )?;
        let result_mic_label = b.create(Class::Label, result_mic_btn)?;
        b.align(result_mic_label, Align::Center, 0, 0)?;
        b.style(result_mic_label, Prop::TextColor, 0, COLOR_PRIMARY_TEXT)?;
        b.text(result_mic_label, "Mic")?;

        flush(b)?;

        // --- 5. Approval View ---
        let approval_view = b.create(Class::Obj, ROOT)?;
        b.size(approval_view, stock::SCREEN, stock::SCREEN)?;
        b.align(approval_view, Align::Center, 0, 0)?;
        style_transparent_container(b, approval_view)?;
        b.flags(approval_view, &[Flag::Hidden], &[])?;

        let header_label = b.create(Class::Label, approval_view)?;
        b.size(header_label, 240, 30)?;
        b.align(header_label, Align::TopMid, 0, APPR_HEADER_Y)?;
        b.style(header_label, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(header_label, Prop::TextAlign, 0, 2)?;
        b.style(header_label, Prop::TextColor, 0, COLOR_AMBER)?;
        b.text(header_label, "APPROVAL")?;

        let tool_label = b.create(Class::Label, approval_view)?;
        b.size(tool_label, 320, 40)?;
        b.align(tool_label, Align::TopMid, 0, APPR_TOOL_Y)?;
        b.style(tool_label, Prop::TextAlign, 0, 2)?;
        b.long_mode(tool_label, LongMode::Dot)?;
        b.text(tool_label, "tool")?;

        let perm_card = b.create(Class::Obj, approval_view)?;
        b.size(perm_card, APPR_CARD_W, APPR_CARD_H)?;
        b.align(perm_card, Align::TopMid, 0, APPR_CARD_Y)?;
        b.style(perm_card, Prop::BgColor, 0, COLOR_SURFACE_DARK)?;
        b.style(perm_card, Prop::BgOpa, 0, 255)?;
        b.style(perm_card, Prop::Radius, 0, 28)?;
        b.style(perm_card, Prop::BorderColor, 0, COLOR_BORDER_DARK)?;
        b.style(perm_card, Prop::BorderWidth, 0, 2)?;
        b.flags(perm_card, &[], &[Flag::Scrollable, Flag::Clickable])?;

        let perm_msg_label = b.create(Class::Label, perm_card)?;
        b.size(perm_msg_label, APPR_CARD_W - 32, APPR_CARD_H - 22)?;
        b.align(perm_msg_label, Align::Center, 0, 0)?;
        b.style(perm_msg_label, Prop::TextFont, 0, SMALL_FONT as i32)?;
        b.style(perm_msg_label, Prop::TextAlign, 0, 2)?;
        b.long_mode(perm_msg_label, LongMode::Wrap)?;
        b.text(perm_msg_label, "")?;
        flush(b)?;

        let btn_row = b.create(Class::Obj, approval_view)?;
        b.size(btn_row, APPR_BTN_W * 2 + APPR_BTN_GAP, APPR_BTN_H)?;
        b.align(btn_row, Align::TopMid, 0, APPR_ROW_Y)?;
        style_transparent_container(b, btn_row)?;
        b.style(btn_row, Prop::PadColumn, 0, APPR_BTN_GAP)?;
        b.flex(
            btn_row,
            Flow::Row,
            FlexAlign::Center,
            FlexAlign::Center,
            FlexAlign::Center,
        )?;

        let reject_btn = b.create(Class::Btn, btn_row)?;
        b.size(reject_btn, APPR_BTN_W, APPR_BTN_H)?;
        style_pill_btn(
            b,
            reject_btn,
            COLOR_DANGER_BG,
            COLOR_DANGER_PRESSED,
            COLOR_DANGER_ACCENT,
            2,
        )?;
        let reject_label = b.create(Class::Label, reject_btn)?;
        b.align(reject_label, Align::Center, 0, 0)?;
        b.style(reject_label, Prop::TextColor, 0, COLOR_DANGER_ACCENT)?;
        b.text(reject_label, "Reject")?;

        let approve_btn = b.create(Class::Btn, btn_row)?;
        b.size(approve_btn, APPR_BTN_W, APPR_BTN_H)?;
        style_pill_btn(
            b,
            approve_btn,
            COLOR_APPROVE_BG,
            COLOR_APPROVE_PRESSED,
            COLOR_EMERALD,
            2,
        )?;
        let approve_label = b.create(Class::Label, approve_btn)?;
        b.align(approve_label, Align::Center, 0, 0)?;
        b.style(approve_label, Prop::TextColor, 0, COLOR_EMERALD)?;
        b.text(approve_label, "Approve")?;

        flush(b)?;

        Ok(Self {
            voice_view,
            conn_dot,
            voice_circle_btn,
            mic_glyph_group,
            stop_square,
            rec_dot,
            voice_time_label,
            voice_bars,
            voice_caption_label,
            voice_result_btn,
            voice_rec_row,
            voice_cancel_btn,
            voice_send_btn,
            running_view,
            matrix_dots,
            running_msg_label,
            abort_btn,
            abort_label,
            draft_view,
            draft_msg_label,
            draft_del_btn,
            draft_send_btn,
            result_view,
            result_card,
            result_msg_label,
            result_back_btn,
            result_mic_btn,
            approval_view,
            tool_label,
            perm_msg_label,
            reject_btn,
            approve_btn,
            last_hash: 0,
            last_dot_colors: [-1; MATRIX_DOTS],
            last_bar_heights: [VOICE_BAR_MIN_H as u8; VOICE_BARS],
            last_bars_active: false,
            last_draft_opa: 255,
            last_res_opa: 255,
            last_res_label_h: 240,
            last_knob_on_result: false,
        })
    }

    fn show_only(&self, b: &mut Batch, active: Obj) -> Result<(), LvError> {
        for view in [
            self.voice_view,
            self.running_view,
            self.draft_view,
            self.result_view,
            self.approval_view,
        ] {
            if view == active {
                b.flags(view, &[], &[Flag::Hidden])?;
            } else {
                b.flags(view, &[Flag::Hidden], &[])?;
            }
        }
        Ok(())
    }

    /// Synchronize LVGL widgets to `model`, emitting only changed commands.
    pub fn sync(
        &mut self,
        b: &mut Batch,
        flush: &mut impl FnMut(&mut Batch) -> Result<(), LvError>,
        model: &AppModel,
    ) -> Result<(), LvError> {
        let matrix_active = model.pending.is_none()
            && model.voice_phase == VoicePhase::Idle
            && !model.show_result
            && model.agent_state == AgentState::Running;

        let mut h = 2_166_136_261u32;
        h = fnv1a(
            &[
                model.connected as u8,
                model.agent_state as u8,
                model.sending as u8,
                model.pending.is_some() as u8,
                model.voice_phase as u8,
                model.show_result as u8,
                (!model.result_text.is_empty()) as u8,
                model.rec_elapsed_sec,
                model.stream_words_shown as u8,
                model.stream_opa,
                model.res_words_shown as u8,
                model.res_opa,
            ],
            h,
        );
        h = fnv1a(&model.voice_bars, h);
        h = fnv1a(model.voice_caption_text().as_bytes(), h);
        h = fnv1a(model.running_display_text().as_bytes(), h);
        if matrix_active {
            h = fnv1a(&model.matrix_phase_ms.to_le_bytes(), h);
        }
        if let Some(p) = &model.pending {
            h = fnv1a(p.id.as_str().as_bytes(), h);
            h = fnv1a(p.tool.as_str().as_bytes(), h);
            h = fnv1a(model.approval_display_text().as_bytes(), h);
        }
        if let Some(d) = &model.draft {
            h = fnv1a(d.id.as_str().as_bytes(), h);
            h = fnv1a(model.draft_display_text().as_bytes(), h);
        }
        if model.show_result {
            h = fnv1a(model.result_display_text().as_bytes(), h);
        }
        if h == self.last_hash {
            return Ok(());
        }

        if let Some(p) = &model.pending {
            self.show_only(b, self.approval_view)?;
            self.last_knob_on_result = false;
            b.text(self.tool_label, p.tool.as_str())?;
            b.text(self.perm_msg_label, model.approval_display_text())?;
        } else if model.voice_phase == VoicePhase::Review && model.draft.is_some() {
            self.show_only(b, self.draft_view)?;
            self.last_knob_on_result = false;
            if self.last_draft_opa != model.stream_opa {
                b.style(
                    self.draft_msg_label,
                    Prop::TextOpa,
                    0,
                    model.stream_opa as i32,
                )?;
                self.last_draft_opa = model.stream_opa;
            }
            b.text(self.draft_msg_label, model.draft_display_text())?;
        } else if model.show_result && !model.result_text.is_empty() {
            self.show_only(b, self.result_view)?;
            if !self.last_knob_on_result {
                // Route physical rotating crown directly to the scrollable result card!
                b.knob(self.result_card)?;
                self.last_knob_on_result = true;
            }
            if self.last_res_opa != model.res_opa {
                b.style(
                    self.result_msg_label,
                    Prop::TextOpa,
                    0,
                    model.res_opa as i32,
                )?;
                self.last_res_opa = model.res_opa;
            }
            let shown = model.result_display_text();
            // Dynamically size label height to content length so crown scrolling fits long responses cleanly.
            let est_lines = ((model.result_text.as_str().len() as i32) / 16) + 3;
            let want_h = (est_lines * 34).clamp(180, 1200);
            if want_h != self.last_res_label_h {
                b.size(self.result_msg_label, RESULT_CARD_W - 44, want_h)?;
                self.last_res_label_h = want_h;
            }
            b.text(self.result_msg_label, shown)?;
        } else if matrix_active {
            self.show_only(b, self.running_view)?;
            self.last_knob_on_result = false;
            for idx in 0..MATRIX_DOTS {
                let c = matrix_dot_color(model.matrix_phase_ms, idx);
                if self.last_dot_colors[idx] != c {
                    b.style(self.matrix_dots[idx], Prop::BgColor, 0, c)?;
                    self.last_dot_colors[idx] = c;
                }
            }
            b.text(self.running_msg_label, model.running_display_text())?;
            b.text(
                self.abort_label,
                if model.sending { "..." } else { "Abort" },
            )?;
        } else {
            // Default Home Screen: Kokonut UI ai-voice (Idle / Recording / Transcribing)
            self.show_only(b, self.voice_view)?;
            self.last_knob_on_result = false;
            b.style(
                self.conn_dot,
                Prop::BgColor,
                0,
                if model.connected {
                    COLOR_EMERALD
                } else {
                    COLOR_AMBER
                },
            )?;

            let is_rec = model.voice_phase == VoicePhase::Recording;
            let is_trans = model.voice_phase == VoicePhase::Transcribing;

            if is_rec {
                b.style(self.voice_circle_btn, Prop::BgColor, 0, COLOR_REC_BG)?;
                b.style(
                    self.voice_circle_btn,
                    Prop::BgColor,
                    stock::PRESSED,
                    COLOR_REC_PRESSED,
                )?;
                b.style(self.voice_circle_btn, Prop::BorderColor, 0, COLOR_REC_RED)?;
                b.flags(self.mic_glyph_group, &[Flag::Hidden], &[])?;
                b.flags(self.stop_square, &[], &[Flag::Hidden])?;
                b.flags(self.rec_dot, &[], &[Flag::Hidden])?;
                b.style(self.voice_time_label, Prop::TextColor, 0, COLOR_TEXT_PRIMARY)?;
                let mut tbuf = [0u8; 8];
                b.text(
                    self.voice_time_label,
                    format_mm_ss(model.rec_elapsed_sec, &mut tbuf),
                )?;
                b.flags(self.voice_caption_label, &[Flag::Hidden], &[])?;
                b.flags(self.voice_result_btn, &[Flag::Hidden], &[])?;
                b.flags(self.voice_rec_row, &[], &[Flag::Hidden])?;
                b.flags(self.voice_send_btn, &[], &[Flag::Hidden])?;
            } else if is_trans {
                b.style(self.voice_circle_btn, Prop::BgColor, 0, COLOR_SURFACE_PILL)?;
                b.style(
                    self.voice_circle_btn,
                    Prop::BorderColor,
                    0,
                    COLOR_AMBER,
                )?;
                b.flags(self.mic_glyph_group, &[], &[Flag::Hidden])?;
                b.flags(self.stop_square, &[Flag::Hidden], &[])?;
                b.flags(self.rec_dot, &[Flag::Hidden], &[])?;
                b.style(self.voice_time_label, Prop::TextColor, 0, COLOR_AMBER)?;
                b.text(self.voice_time_label, "...")?;
                b.flags(self.voice_caption_label, &[], &[Flag::Hidden])?;
                b.text(self.voice_caption_label, "Transcribing...")?;
                b.flags(self.voice_result_btn, &[Flag::Hidden], &[])?;
                b.flags(self.voice_rec_row, &[Flag::Hidden], &[])?;
            } else {
                // Idle Kokonut UI ai-voice state
                b.style(self.voice_circle_btn, Prop::BgColor, 0, COLOR_SURFACE_PILL)?;
                b.style(
                    self.voice_circle_btn,
                    Prop::BgColor,
                    stock::PRESSED,
                    COLOR_SURFACE_PRESSED,
                )?;
                b.style(
                    self.voice_circle_btn,
                    Prop::BorderColor,
                    0,
                    COLOR_BORDER_RING,
                )?;
                b.flags(self.mic_glyph_group, &[], &[Flag::Hidden])?;
                b.flags(self.stop_square, &[Flag::Hidden], &[])?;
                b.flags(self.rec_dot, &[Flag::Hidden], &[])?;
                b.style(self.voice_time_label, Prop::TextColor, 0, COLOR_TEXT_DIM)?;
                b.text(self.voice_time_label, "00:00")?;
                b.flags(self.voice_caption_label, &[], &[Flag::Hidden])?;
                b.text(self.voice_caption_label, model.voice_caption_text())?;
                b.flags(self.voice_rec_row, &[Flag::Hidden], &[])?;
                if !model.result_text.is_empty() {
                    b.flags(self.voice_result_btn, &[], &[Flag::Hidden])?;
                } else {
                    b.flags(self.voice_result_btn, &[Flag::Hidden], &[])?;
                }
            }

            // Update 20-bar waveform colors & heights
            let bar_color = if is_rec {
                COLOR_TEXT_PRIMARY
            } else {
                COLOR_TEXT_DIM
            };
            let color_changed = is_rec != self.last_bars_active;
            for (i, &target_h) in model.voice_bars.iter().enumerate() {
                if color_changed {
                    b.style(self.voice_bars[i], Prop::BgColor, 0, bar_color)?;
                }
                if self.last_bar_heights[i] != target_h {
                    b.size(self.voice_bars[i], VOICE_BAR_W, target_h as i32)?;
                    self.last_bar_heights[i] = target_h;
                }
            }
            self.last_bars_active = is_rec;
        }

        flush(b)?;
        self.last_hash = h;
        Ok(())
    }

    /// Map an LVGL CLICKED event handle (`Event.x as u16`) to a semantic action.
    pub fn action_for_handle(&self, handle: u16) -> Option<UiAction> {
        if handle == self.voice_circle_btn.0 {
            Some(UiAction::VoiceToggle)
        } else if handle == self.voice_send_btn.0 {
            Some(UiAction::MicStop)
        } else if handle == self.voice_cancel_btn.0 {
            Some(UiAction::MicCancel)
        } else if handle == self.voice_result_btn.0 {
            Some(UiAction::OpenResult)
        } else if handle == self.result_back_btn.0 {
            Some(UiAction::CloseResult)
        } else if handle == self.result_mic_btn.0 {
            Some(UiAction::MicStart)
        } else if handle == self.abort_btn.0 {
            Some(UiAction::Abort)
        } else if handle == self.draft_send_btn.0 {
            Some(UiAction::PromptSend)
        } else if handle == self.draft_del_btn.0 {
            Some(UiAction::PromptDelete)
        } else if handle == self.approve_btn.0 {
            Some(UiAction::Approve)
        } else if handle == self.reject_btn.0 {
            Some(UiAction::Reject)
        } else {
            None
        }
    }
}

#[cfg(test)]
mod tests {
    extern crate std;
    use super::*;
    use crate::protocol::decode_host_msg;
    use std::boxed::Box;
    use wp2_core::lvcmd::{self, Table};

    struct MockLoader {
        table: Table,
        batches: usize,
        total_bytes: usize,
    }

    impl MockLoader {
        fn new() -> Self {
            Self {
                table: Table::new(),
                batches: 0,
                total_bytes: 0,
            }
        }

        fn flush(&mut self, b: &mut Batch, font_mask: u8) -> Result<(), LvError> {
            if b.bytes().is_empty() {
                return Ok(());
            }
            assert!(b.bytes().len() <= BUF);
            assert_eq!(lvcmd::validate(b.bytes(), &self.table, font_mask), Ok(()));
            for rec in lvcmd::records(b.bytes()) {
                lvcmd::apply(&mut self.table, &rec.unwrap());
            }
            self.batches += 1;
            self.total_bytes += b.bytes().len();
            b.clear();
            Ok(())
        }
    }

    #[test]
    fn screen_builds_kokonut_home_matrix_running_and_crown_scrollable_result() {
        let mut f = Batch::with_buf(Box::leak(Box::new([0; BUF])));
        Screen::fonts(&mut f).unwrap();
        assert_eq!(lvcmd::validate(f.bytes(), &Table::new(), 0), Ok(()));

        let mut b = Batch::with_buf(Box::leak(Box::new([0; BUF])));
        let mut loader = MockLoader::new();
        let mut screen = Screen::build(&mut b, &mut |b| loader.flush(b, 0b11)).unwrap();

        let mut model = AppModel::new();
        model.init_defaults();
        screen
            .sync(&mut b, &mut |b| loader.flush(b, 0b11), &model)
            .unwrap();
        assert_eq!(
            screen.action_for_handle(screen.voice_circle_btn.0),
            Some(UiAction::VoiceToggle)
        );

        // 1. Tap Kokonut circle -> Recording waveform shifts left at VOICE_SAMPLE_MS intervals
        model.start_recording(1000);
        assert!(model.record_level(1000 + VOICE_SAMPLE_MS, 3200));
        assert!(model.voice_bars[VOICE_BARS - 1] > VOICE_BAR_MIN_H as u8);
        screen
            .sync(&mut b, &mut |b| loader.flush(b, 0b11), &model)
            .unwrap();

        // 2. Draft Review -> Streaming Text word-by-word reveal
        model.start_transcribing(2000);
        model.apply_host_msg(
            decode_host_msg(br#"{"t":"draft","id":"d_1","m":"Fix the failing tests"}"#).unwrap(),
            3000,
        );
        assert_eq!(model.draft_display_text(), "Fix");
        assert!(model.tick(3060));
        assert_eq!(model.draft_display_text(), "Fix the");
        screen
            .sync(&mut b, &mut |b| loader.flush(b, 0b11), &model)
            .unwrap();

        // 3. Running state -> 4x4 Matrix dot loader
        model.cancel_voice();
        model.apply_host_msg(
            decode_host_msg(br#"{"t":"status","s":"running","m":"Thinking..."}"#).unwrap(),
            3500,
        );
        screen
            .sync(&mut b, &mut |b| loader.flush(b, 0b11), &model)
            .unwrap();
        assert!(model.tick(3500 + MATRIX_FRAME_MS));
        screen
            .sync(&mut b, &mut |b| loader.flush(b, 0b11), &model)
            .unwrap();

        // 4. Chunked Plain-Text Result View -> binds crown via b.knob(result_card)
        let fx0 = model.apply_host_msg(
            decode_host_msg(br#"{"t":"res","i":0,"n":2,"m":"All tests "}"#).unwrap(),
            4000,
        );
        assert!(!fx0.wake_and_buzz);
        let fx1 = model.apply_host_msg(
            decode_host_msg(br#"{"t":"res","i":1,"n":2,"m":"passed cleanly."}"#).unwrap(),
            4020,
        );
        assert!(fx1.wake_and_buzz);
        assert!(model.show_result);
        screen
            .sync(&mut b, &mut |b| loader.flush(b, 0b11), &model)
            .unwrap();
        assert!(screen.last_knob_on_result);

        // 5. Approval View -> Approve
        let fx = model.apply_host_msg(
            decode_host_msg(br#"{"t":"perm","id":"perm_1","tool":"bash","m":"Run pytest?"}"#)
                .unwrap(),
            5000,
        );
        assert!(fx.wake_and_buzz);
        screen
            .sync(&mut b, &mut |b| loader.flush(b, 0b11), &model)
            .unwrap();
        assert_eq!(
            screen.action_for_handle(screen.approve_btn.0),
            Some(UiAction::Approve)
        );
    }

    #[test]
    fn round_screen_geometry_fits_inside_466_disc() {
        let r_sq = 233i64 * 233i64;
        let check_rect = |w: i32, y: i16, h: i32| {
            let x0 = (466 - w) / 2;
            let corners = [
                (x0, y as i32),
                (x0 + w, y as i32),
                (x0, y as i32 + h),
                (x0 + w, y as i32 + h),
            ];
            for (cx, cy) in corners {
                let dx = (cx - 233) as i64;
                let dy = (cy - 233) as i64;
                assert!(
                    dx * dx + dy * dy <= r_sq + 2800,
                    "corner ({cx}, {cy}) outside 466px round disc"
                );
            }
        };
        check_rect(VOICE_CIRCLE_SIZE, VOICE_CIRCLE_Y, VOICE_CIRCLE_SIZE);
        check_rect(VOICE_WAVE_W, VOICE_WAVE_Y, VOICE_WAVE_H);
        check_rect(SMALL_BTN_W * 2 + SMALL_BTN_GAP, VOICE_ROW_Y, SMALL_BTN_H);
        check_rect(RUN_CARD_W, RUN_CARD_Y, RUN_CARD_H);
        check_rect(DRAFT_CARD_W, DRAFT_CARD_Y, DRAFT_CARD_H);
        check_rect(RESULT_CARD_W, RESULT_CARD_Y, RESULT_CARD_H);
        check_rect(APPR_CARD_W, APPR_CARD_Y, APPR_CARD_H);
    }
}
