#![cfg_attr(
    any(target_os = "none", wp2_sim),
    no_main,
    cfg_attr(target_os = "none", no_std)
)]

#[cfg_attr(not(target_os = "none"), allow(dead_code))]
mod protocol;
#[cfg_attr(not(target_os = "none"), allow(dead_code))]
mod ui;

#[cfg(not(any(target_os = "none", wp2_sim)))]
fn main() {}

#[cfg(any(target_os = "none", wp2_sim))]
mod device {
    use crate::protocol::{
        ABORT_MSG, MIC_CANCEL_MSG, MIC_START_MSG, MIC_STOP_MSG, PING_MSG, decode_host_msg,
        encode_prompt_action, encode_resp,
    };
    use crate::ui::{AppModel, Screen, UiAction, VoicePhase};
    use cmf_wp2_app::adpcm::{BLOCK_HEADER, State as AdpcmState, encode_block};
    use cmf_wp2_app::lv::Batch;
    use cmf_wp2_app::{Api, BUTTON, LV, MSG_MAX, PAUSE, RESUME};
    use cmf_wp2_ui::haptic::{ALERT, Motor, TICK};

    cmf_wp2_app::entry!(main);
    cmf_wp2_app::app_icon!();
    cmf_wp2_app::app_features!(cmf_wp2_app::WIDGET | cmf_wp2_app::PAGE);

    const CLICKED: i16 = 7;
    const PING_RETRY_MS: u32 = 3_000;
    const AWAKE_MS: u32 = 20_000;
    const TICK_MS: u32 = 100;
    const ANIM_TICK_MS: u32 = 120;
    const REC_TICK_MS: u32 = 20;
    const MAX_RECORD_MS: u32 = 15_000;
    const SAMPLES_PER_FRAME: usize = 240; // 30 ms @ 8 kHz -> 125 B ADPCM frame (< 128 B MSG_MAX)

    // Mic calibration constants (avoids Voice::pump's n < READ bug when DMA reads are multiples of 256 B).
    const MIC_READ_LEN: usize = 256;
    const MEASURE_MS: u32 = 350;
    const STEREO_RATE: u32 = 48_000;
    const TARGET_PEAK: i32 = 22_000;
    const GAIN_MAX: i32 = 12 * 256;

    // Loader requires mic_read destination buffer to live inside the app block (static, not stack).
    static mut MIC_RAW: [u8; MIC_READ_LEN] = [0; MIC_READ_LEN];

    /// Send a control message, retrying briefly if the 4-slot stub outbox is busy (-11).
    fn send_reliable(api: &Api, data: &[u8]) -> i32 {
        let mut rc = api.send(data);
        for _ in 0..25 {
            if rc != -11 {
                break;
            }
            api.event(10);
            rc = api.send(data);
        }
        rc
    }

    struct AudioRecorder {
        active: bool,
        measure_start: Option<(u32, u32)>,
        bytes_seen: u32,
        channels: u8,
        sample_idx: u32,
        pend: Option<i32>,
        level: i32,
        env: i32,
        gain: i32,
        adpcm: AdpcmState,
        samples: [i16; SAMPLES_PER_FRAME],
        sample_len: usize,
        seq: u8,
        frame: [u8; MSG_MAX],
        // Small 4-frame queue so transient -11 outbox full never drops audio blocks.
        tx_q: [[u8; MSG_MAX]; 4],
        tx_len: [u8; 4],
        tx_head: usize,
        tx_count: usize,
    }

    impl AudioRecorder {
        const fn new() -> Self {
            Self {
                active: false,
                measure_start: None,
                bytes_seen: 0,
                channels: 0,
                sample_idx: 0,
                pend: None,
                level: 0,
                env: 0,
                gain: GAIN_MAX,
                adpcm: AdpcmState {
                    predictor: 0,
                    index: 0,
                },
                samples: [0; SAMPLES_PER_FRAME],
                sample_len: 0,
                seq: 0,
                frame: [0; MSG_MAX],
                tx_q: [[0; MSG_MAX]; 4],
                tx_len: [0; 4],
                tx_head: 0,
                tx_count: 0,
            }
        }

        fn start(&mut self, api: &Api) -> i32 {
            let rc = api.mic_open();
            if rc != 0 {
                return rc;
            }
            self.active = true;
            self.measure_start = None;
            self.bytes_seen = 0;
            self.channels = 0;
            self.sample_idx = 0;
            self.pend = None;
            self.level = 0;
            self.env = 0;
            self.gain = GAIN_MAX;
            self.adpcm = AdpcmState {
                predictor: 0,
                index: 0,
            };
            self.sample_len = 0;
            self.seq = 0;
            self.tx_head = 0;
            self.tx_count = 0;
            0
        }

        fn stop(&mut self, api: &Api) {
            if self.active {
                self.active = false;
                let _ = api.mic_close();
            }
            self.sample_len = 0;
            self.tx_count = 0;
        }

        fn agc(&mut self, v: i32) -> i16 {
            let a = v.abs();
            if a > self.env {
                self.env = a;
            } else {
                self.env -= (self.env >> 11) + 1;
                self.env = self.env.max(0);
            }
            let want = if self.env < 64 {
                GAIN_MAX
            } else {
                (TARGET_PEAK * 256 / self.env).clamp(256, GAIN_MAX)
            };
            self.gain = if want < self.gain {
                want
            } else {
                self.gain + ((want - self.gain) >> 9).max(1).min(want - self.gain)
            };
            ((v * self.gain) >> 8).clamp(-32768, 32767) as i16
        }

        fn drain_tx(&mut self, api: &Api) {
            while self.tx_count > 0 {
                let idx = self.tx_head;
                let len = self.tx_len[idx] as usize;
                let rc = api.send(&self.tx_q[idx][..len]);
                if rc == -11 {
                    break;
                }
                self.tx_head = (self.tx_head + 1) % 4;
                self.tx_count -= 1;
            }
        }

        fn queue_or_send_block(&mut self, api: &Api, count: usize) {
            self.drain_tx(api);
            self.frame[0] = b'A';
            self.frame[1] = self.seq;
            self.seq = self.seq.wrapping_add(1);
            let n = encode_block(&mut self.adpcm, &self.samples[..count], &mut self.frame[2..]);
            if n < BLOCK_HEADER {
                return;
            }
            let total = 2 + n;
            if self.tx_count == 0 && api.send(&self.frame[..total]) != -11 {
                return;
            }
            if self.tx_count < 4 {
                let slot = (self.tx_head + self.tx_count) % 4;
                self.tx_q[slot][..total].copy_from_slice(&self.frame[..total]);
                self.tx_len[slot] = total as u8;
                self.tx_count += 1;
            }
        }

        fn flush_all(&mut self, api: &Api) {
            let even = self.sample_len & !1;
            if even >= 2 {
                self.queue_or_send_block(api, even);
            }
            self.sample_len = 0;
            for _ in 0..10 {
                self.drain_tx(api);
                if self.tx_count == 0 {
                    break;
                }
                api.event(10);
            }
        }

        /// Drain mic PCM, auto-detect mono/stereo by byte rate, and stream 8 kHz IMA ADPCM frames.
        /// Returns `Ok(peak_level)` or `Err(mic_error_code)`.
        fn pump(&mut self, api: &Api) -> Result<i32, i32> {
            if !self.active {
                return Ok(0);
            }
            self.drain_tx(api);

            let raw = unsafe { &mut *core::ptr::addr_of_mut!(MIC_RAW) };
            for _ in 0..32 {
                let n = api.mic_read(raw);
                if n < 0 {
                    return Err(n);
                }
                if n == 0 {
                    break;
                }
                let n_usize = n as usize;
                self.bytes_seen = self.bytes_seen.wrapping_add(n as u32);

                if self.channels == 0 {
                    // Always track peak level even while calibrating channel count.
                    for s in raw[..n_usize].chunks_exact(2) {
                        let v = i32::from(i16::from_le_bytes([s[0], s[1]]));
                        self.level = self.level.max(v.abs());
                    }
                    let now = api.now();
                    match self.measure_start {
                        None => {
                            self.measure_start = Some((now, self.bytes_seen));
                        }
                        Some((t0, b0)) => {
                            let ms = now.wrapping_sub(t0);
                            if ms >= MEASURE_MS {
                                let bps = (self.bytes_seen.wrapping_sub(b0)) * 1000 / ms.max(1);
                                self.channels = if bps > STEREO_RATE { 2 } else { 1 };
                            }
                        }
                    }
                    if n_usize < MIC_READ_LEN {
                        break;
                    }
                    continue;
                }

                for s in raw[..n_usize].chunks_exact(2) {
                    let ch = self.sample_idx % u32::from(self.channels);
                    self.sample_idx = self.sample_idx.wrapping_add(1);
                    if ch != 0 {
                        continue;
                    }
                    let v = i32::from(i16::from_le_bytes([s[0], s[1]]));
                    self.level = self.level.max(v.abs());
                    match self.pend.take() {
                        None => self.pend = Some(v),
                        Some(a) => {
                            let avg = self.agc((a + v) / 2);
                            self.samples[self.sample_len] = avg;
                            self.sample_len += 1;
                            if self.sample_len >= SAMPLES_PER_FRAME {
                                self.queue_or_send_block(api, SAMPLES_PER_FRAME);
                                self.sample_len = 0;
                            }
                        }
                    }
                }
                if n_usize < MIC_READ_LEN {
                    break;
                }
            }

            Ok(core::mem::take(&mut self.level))
        }
    }

    // Kept in statics off the 8 KiB app stack (per cmf-watch-sdk docs/app-guide.md).
    static mut MODEL: AppModel = AppModel::new();
    static mut SCREEN: Option<Screen> = None;
    static mut RECORDER: AudioRecorder = AudioRecorder::new();

    fn after(now: u32, t: u32) -> bool {
        (now.wrapping_sub(t) as i32) >= 0
    }

    fn paused(api: &Api) -> bool {
        loop {
            match api.event(u32::MAX).map(|e| e.kind) {
                Some(RESUME) => return true,
                Some(BUTTON) => return false,
                _ => {}
            }
        }
    }

    fn update_widget(api: &Api, model: &AppModel) {
        let value = if model.pending.is_some() {
            "Approval\npending"
        } else {
            model.agent_state.label()
        };
        api.widget("OpenCode", value);
    }

    fn main(api: &'static Api) -> i32 {
        let Some(lv) = api.lv() else { return -95 };
        let Some(mut b) = Batch::new() else { return -1 };

        if Screen::fonts(&mut b).and_then(|_| b.submit(&lv)).is_err() {
            return 1;
        }

        let mut flush = |b: &mut Batch| b.submit(&lv);
        let scr_slot = unsafe { &mut *&raw mut SCREEN };
        let Ok(built) = Screen::build(&mut b, &mut flush) else {
            return 2;
        };
        let screen = scr_slot.insert(built);

        let model = unsafe { &mut *&raw mut MODEL };
        model.init_defaults();
        let _ = screen.sync(&mut b, &mut flush, model);

        let recorder = unsafe { &mut *&raw mut RECORDER };

        let mut motor = Motor::new(api);
        let mut awake_until: Option<u32> = None;

        let _ = send_reliable(api, PING_MSG);
        let mut last_ping: Option<u32> = Some(api.now());

        loop {
            let now = api.now();
            motor.update();

            if awake_until.is_some_and(|t| after(now, t)) {
                api.keep_screen_on(false);
                awake_until = None;
            }

            if model.voice_phase == VoicePhase::Recording {
                match recorder.pump(api) {
                    Ok(lvl) => {
                        if now.wrapping_sub(model.rec_started_at) >= MAX_RECORD_MS {
                            recorder.flush_all(api);
                            recorder.stop(api);
                            model.start_transcribing(now);
                            motor.play(TICK);
                            let _ = send_reliable(api, MIC_STOP_MSG);
                            let _ = screen.sync(&mut b, &mut flush, model);
                        } else if model.record_level(now, lvl) {
                            let _ = screen.sync(&mut b, &mut flush, model);
                        }
                    }
                    Err(err_code) => {
                        recorder.stop(api);
                        model.cancel_voice();
                        let _ = send_reliable(api, MIC_CANCEL_MSG);
                        model.status_msg.set(if err_code == -12 {
                            "Mic memory error"
                        } else if err_code == -22 {
                            "Mic needs loader 6+"
                        } else {
                            "Mic read failed"
                        });
                        let _ = screen.sync(&mut b, &mut flush, model);
                    }
                }
            }

            if model.tick(now) {
                let _ = screen.sync(&mut b, &mut flush, model);
            }

            if !model.connected
                && last_ping.is_none_or(|t| now.wrapping_sub(t) >= PING_RETRY_MS)
            {
                let _ = api.send(PING_MSG);
                last_ping = Some(now);
            }

            let step_ms = if model.voice_phase == VoicePhase::Recording {
                REC_TICK_MS
            } else if model.needs_fast_tick() {
                ANIM_TICK_MS
            } else {
                TICK_MS
            };
            let wait = motor.wait().unwrap_or(step_ms).min(step_ms);
            if let Some(ev) = api.event(wait) {
                match ev.kind {
                    BUTTON => break,
                    PAUSE => {
                        motor.off();
                        if model.voice_phase == VoicePhase::Recording {
                            recorder.stop(api);
                            model.cancel_voice();
                            let _ = send_reliable(api, MIC_CANCEL_MSG);
                        }
                        api.keep_screen_on(false);
                        awake_until = None;
                        if !paused(api) {
                            break;
                        }
                        let _ = send_reliable(api, PING_MSG);
                        last_ping = Some(api.now());
                        let _ = screen.sync(&mut b, &mut flush, model);
                    }
                    RESUME => {
                        let _ = send_reliable(api, PING_MSG);
                        last_ping = Some(api.now());
                    }
                    LV if ev.y == CLICKED => {
                        let tap_now = api.now();
                        if !model.is_locked(tap_now) {
                            if let Some(action) = screen.action_for_handle(ev.x as u16) {
                                match action {
                                    UiAction::Approve | UiAction::Reject => {
                                        if let Some(pending) = model.pending {
                                            let mut out = [0u8; MSG_MAX];
                                            if let Some(frame) = encode_resp(
                                                pending.id.as_str(),
                                                action == UiAction::Approve,
                                                &mut out,
                                            ) {
                                                model.begin_send(tap_now);
                                                motor.play(TICK);
                                                let _ = send_reliable(api, frame);
                                                let _ = screen.sync(&mut b, &mut flush, model);
                                            }
                                        }
                                    }
                                    UiAction::Abort => {
                                        model.begin_send(tap_now);
                                        motor.play(TICK);
                                        let _ = send_reliable(api, ABORT_MSG);
                                        let _ = screen.sync(&mut b, &mut flush, model);
                                    }
                                    UiAction::VoiceToggle => {
                                        if model.voice_phase == VoicePhase::Recording {
                                            let _ = recorder.pump(api);
                                            recorder.flush_all(api);
                                            recorder.stop(api);
                                            model.start_transcribing(tap_now);
                                            motor.play(TICK);
                                            let _ = send_reliable(api, MIC_STOP_MSG);
                                            let _ = screen.sync(&mut b, &mut flush, model);
                                        } else if model.voice_phase == VoicePhase::Idle {
                                            let rc = recorder.start(api);
                                            if rc == 0 {
                                                model.start_recording(tap_now);
                                                motor.play(TICK);
                                                api.keep_screen_on(true);
                                                awake_until = Some(tap_now.wrapping_add(AWAKE_MS));
                                                let _ = send_reliable(api, MIC_START_MSG);
                                            } else {
                                                model.status_msg.set(if rc == -22 {
                                                    "Mic needs loader 6+"
                                                } else {
                                                    "Mic unavailable"
                                                });
                                            }
                                            let _ = screen.sync(&mut b, &mut flush, model);
                                        }
                                    }
                                    UiAction::MicStart => {
                                        let rc = recorder.start(api);
                                        if rc == 0 {
                                            model.start_recording(tap_now);
                                            motor.play(TICK);
                                            api.keep_screen_on(true);
                                            awake_until = Some(tap_now.wrapping_add(AWAKE_MS));
                                            let _ = send_reliable(api, MIC_START_MSG);
                                        } else {
                                            model.status_msg.set(if rc == -22 {
                                                "Mic needs loader 6+"
                                            } else {
                                                "Mic unavailable"
                                            });
                                        }
                                        let _ = screen.sync(&mut b, &mut flush, model);
                                    }
                                    UiAction::MicStop => {
                                        let _ = recorder.pump(api);
                                        recorder.flush_all(api);
                                        recorder.stop(api);
                                        model.start_transcribing(tap_now);
                                        motor.play(TICK);
                                        let _ = send_reliable(api, MIC_STOP_MSG);
                                        let _ = screen.sync(&mut b, &mut flush, model);
                                    }
                                    UiAction::MicCancel => {
                                        recorder.stop(api);
                                        model.cancel_voice();
                                        motor.play(TICK);
                                        let _ = send_reliable(api, MIC_CANCEL_MSG);
                                        let _ = screen.sync(&mut b, &mut flush, model);
                                    }
                                    UiAction::PromptSend | UiAction::PromptDelete => {
                                        if let Some(draft) = model.draft {
                                            let mut out = [0u8; MSG_MAX];
                                            if let Some(frame) = encode_prompt_action(
                                                draft.id.as_str(),
                                                action == UiAction::PromptSend,
                                                &mut out,
                                            ) {
                                                model.begin_send(tap_now);
                                                motor.play(TICK);
                                                let _ = send_reliable(api, frame);
                                                let _ = screen.sync(&mut b, &mut flush, model);
                                            }
                                        }
                                    }
                                    UiAction::OpenResult => {
                                        model.open_result(tap_now);
                                        motor.play(TICK);
                                        let _ = screen.sync(&mut b, &mut flush, model);
                                    }
                                    UiAction::CloseResult => {
                                        model.close_result();
                                        motor.play(TICK);
                                        let _ = screen.sync(&mut b, &mut flush, model);
                                    }
                                }
                            }
                        }
                    }
                    _ => {}
                }
            }

            let mut msg_buf = [0u8; MSG_MAX];
            let mut changed = false;
            let mut wake_and_buzz = false;
            let recv_now = api.now();
            while let Some(raw) = api.recv(&mut msg_buf) {
                if let Some(host_msg) = decode_host_msg(raw) {
                    let fx = model.apply_host_msg(host_msg, recv_now);
                    changed |= fx.changed;
                    wake_and_buzz |= fx.wake_and_buzz;
                }
            }
            if changed {
                let _ = screen.sync(&mut b, &mut flush, model);
            }
            if wake_and_buzz {
                motor.play(ALERT);
                api.keep_screen_on(true);
                awake_until = Some(api.now().wrapping_add(AWAKE_MS));
            }
        }

        recorder.stop(api);
        motor.off();
        api.keep_screen_on(false);
        update_widget(api, model);
        0
    }
}
