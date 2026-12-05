/**
 * Adapted directly from @kokonutui AI Voice v2.1.0 (`kokonutui.com/r/ai-voice.json`)
 * Wired with live Web Audio microphone metering and playback support.
 */

import { ArrowUp, Mic, Pause, Play, X } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";

type Mode = "idle" | "recording" | "review";

const BAR_COUNT = 48;
const BAR_IDS = Array.from({ length: BAR_COUNT + 1 }, (_, i) => `bar-${i}`);
const BAR_PITCH = 5;
const SAMPLE_MS = 70;
const REST_LEVEL = 0.12;
const STILL_LEVELS = BAR_IDS.map(
  (_, i) => 0.25 + 0.5 * Math.abs(Math.sin(i * 0.55) * Math.cos(i * 0.21))
);
const EASE_OUT = "cubic-bezier(0.23, 1, 0.32, 1)";
const EDGE_MASK =
  "linear-gradient(to right, transparent, black 18%, black 92%, transparent)";

function createVoiceSimulator() {
  let speaking = false;
  let switchAt = 0;
  let gate = 0;
  return (time: number) => {
    if (time >= switchAt) {
      speaking = !speaking;
      switchAt =
        time +
        (speaking ? 700 + Math.random() * 1600 : 180 + Math.random() * 500);
    }
    gate += ((speaking ? 1 : 0) - gate) * 0.35;
    const t = time / 1000;
    const syllable = Math.abs(
      Math.sin(t * Math.PI * 4.4 + Math.sin(t * 1.7) * 2)
    );
    const grain = 0.65 + Math.random() * 0.35;
    return REST_LEVEL + gate * syllable * grain * (1 - REST_LEVEL);
  };
}

function condense(take: number[]) {
  if (take.length === 0) {
    return STILL_LEVELS.slice(0, BAR_COUNT);
  }
  return Array.from({ length: BAR_COUNT }, (_, i) => {
    const from = Math.floor((i / BAR_COUNT) * take.length);
    const to = Math.max(
      from + 1,
      Math.floor(((i + 1) / BAR_COUNT) * take.length)
    );
    return Math.max(REST_LEVEL, ...take.slice(from, to));
  });
}

const formatTime = (seconds: number) => {
  const whole = Math.floor(seconds);
  const mins = Math.floor(whole / 60);
  const secs = whole % 60;
  return `${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`;
};

const setScales = (
  bars: (HTMLSpanElement | null)[],
  levels: readonly number[]
) => {
  bars.forEach((bar, i) => {
    if (bar) {
      bar.style.transform = `scaleY(${(levels[i] ?? REST_LEVEL).toFixed(3)})`;
    }
  });
};

type Face = "mic" | "stop" | "play" | "pause";

const mainLabelFor = (mode: Mode, playing: boolean) => {
  if (mode === "recording") return "Stop recording";
  if (mode === "review") return playing ? "Pause playback" : "Play recording";
  return "Start recording";
};

const timerText = (
  mode: Mode,
  seconds: number,
  duration: number,
  playing: boolean,
  playhead: number
) => {
  if (mode === "review") {
    return formatTime(playing || playhead > 0 ? playhead : duration);
  }
  return formatTime(mode === "recording" ? seconds : 0);
};

const FACE_CLASS =
  "absolute transition-[opacity,filter,scale] duration-200 ease-[cubic-bezier(0.23,1,0.32,1)] motion-reduce:transition-opacity";
const faceState = (visible: boolean) =>
  visible ? "scale-100 opacity-100 blur-0" : "scale-50 opacity-0 blur-[3px]";

function ButtonFaces({ visible }: { visible: Record<Face, boolean> }) {
  const icon = "h-6 w-6 text-black/90 dark:text-white/90";
  return (
    <>
      <Mic
        aria-hidden="true"
        className={cn(FACE_CLASS, icon, faceState(visible.mic))}
      />
      <span
        aria-hidden="true"
        className={cn(
          FACE_CLASS,
          "h-5 w-5 rounded-[6px] bg-red-500 dark:bg-red-400",
          faceState(visible.stop)
        )}
      />
      <Play
        aria-hidden="true"
        className={cn(
          FACE_CLASS,
          icon,
          "fill-current",
          faceState(visible.play)
        )}
      />
      <Pause
        aria-hidden="true"
        className={cn(
          FACE_CLASS,
          icon,
          "fill-current",
          faceState(visible.pause)
        )}
      />
    </>
  );
}

const ACTION_FOCUS =
  "focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-black/20 dark:focus-visible:ring-white/30";

function ReviewActions({
  onDiscard,
  onSend,
  busy,
}: {
  onDiscard: () => void;
  onSend: () => void;
  busy?: boolean;
}) {
  return (
    <motion.div
      animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
      className="flex items-center gap-1.5"
      exit={{ opacity: 0, filter: "blur(2px)" }}
      initial={{ opacity: 0, y: 4, filter: "blur(2px)" }}
      transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
    >
      <button
        className={cn(
          "flex h-7 items-center gap-1 rounded-full px-2.5 text-black/60 text-xs transition-colors duration-150 hover:bg-black/5 hover:text-black dark:text-white/60 dark:hover:bg-white/5 dark:hover:text-white cursor-pointer disabled:opacity-40",
          ACTION_FOCUS
        )}
        onClick={onDiscard}
        disabled={busy}
        type="button"
      >
        <X aria-hidden="true" className="size-3.5" />
        Discard
      </button>
      <button
        className={cn(
          "flex h-7 items-center gap-1 rounded-full bg-black px-3 text-white text-xs shadow-[inset_0_1px_0_rgb(255_255_255/0.14),0_1px_2px_rgb(0_0_0/0.16)] transition-colors duration-150 hover:bg-black/80 dark:bg-white dark:text-black dark:hover:bg-white/85 cursor-pointer disabled:opacity-50",
          ACTION_FOCUS
        )}
        onClick={onSend}
        disabled={busy}
        type="button"
      >
        {busy ? "Transcribing..." : "Send"}
        <ArrowUp aria-hidden="true" className="size-3.5" />
      </button>
    </motion.div>
  );
}

interface AIVoiceProps {
  className?: string;
  level?: number;
  externalRecording?: boolean;
  busy?: boolean;
  caption?: string;
  playbackUrl?: string | null;
  onListeningChange?: (listening: boolean) => void;
  onStop?: (duration: number) => void;
  onSend?: (duration: number) => void;
  onDiscard?: () => void;
}

export function AIVoice({
  className,
  level,
  externalRecording = false,
  busy = false,
  caption,
  playbackUrl,
  onListeningChange,
  onStop,
  onSend,
  onDiscard,
}: AIVoiceProps) {
  const [mode, setMode] = useState<Mode>("idle");
  const [seconds, setSeconds] = useState(0);
  const [duration, setDuration] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [playhead, setPlayhead] = useState(0);
  const shouldReduceMotion = useReducedMotion();

  const rootRef = useRef<HTMLDivElement>(null);
  const mainRef = useRef<HTMLButtonElement>(null);
  const rowRef = useRef<HTMLDivElement>(null);
  const ringRef = useRef<HTMLSpanElement>(null);
  const playedRef = useRef<HTMLDivElement>(null);
  const barRefs = useRef<(HTMLSpanElement | null)[]>([]);
  const playedBarRefs = useRef<(HTMLSpanElement | null)[]>([]);
  const takeRef = useRef<number[]>([]);
  const startedAtRef = useRef(0);
  const levelRef = useRef(level);
  const audioElRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    levelRef.current = level;
  }, [level]);

  const recording = mode === "recording" || externalRecording;
  const reviewing = mode === "review" && !externalRecording;

  useEffect(() => {
    const bars = barRefs.current;
    const row = rowRef.current;
    const ring = ringRef.current;
    const root = rootRef.current;
    if (!(recording && row && ring && root)) {
      return;
    }
    takeRef.current = [];

    if (shouldReduceMotion) {
      setScales(bars, STILL_LEVELS);
      takeRef.current = STILL_LEVELS.slice();
      return;
    }

    const simulate = createVoiceSimulator();
    const samples = BAR_IDS.map(() => REST_LEVEL);
    let phase = 0;
    let smooth = 0;
    let last = performance.now();
    let frame = 0;

    const tick = (now: number) => {
      const dt = Math.min(now - last, 100);
      last = now;
      phase += dt / SAMPLE_MS;
      while (phase >= 1) {
        phase -= 1;
        const live = levelRef.current;
        const sample =
          live === undefined
            ? simulate(now)
            : Math.max(REST_LEVEL, Math.min(1, live));
        samples.shift();
        samples.push(sample);
        takeRef.current.push(sample);
      }
      row.style.transform = `translateX(${(-phase * BAR_PITCH).toFixed(2)}px)`;
      setScales(bars, samples);
      const latest = samples.at(-1) ?? REST_LEVEL;
      smooth += (latest - smooth) * 0.18;
      const lift = Math.max(0, smooth - REST_LEVEL);
      ring.style.transform = `scale(${(1 + lift * 0.22).toFixed(3)})`;
      ring.style.opacity = (0.4 + lift * 0.8).toFixed(3);
      frame = requestAnimationFrame(tick);
    };

    last = performance.now();
    frame = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(frame);
      ring.style.transform = "scale(1)";
      ring.style.opacity = "0";
    };
  }, [recording, shouldReduceMotion]);

  useEffect(() => {
    const row = rowRef.current;
    if (recording || !row) return;
    row.style.transform = "translateX(0px)";
    const levels = reviewing
      ? condense(takeRef.current)
      : BAR_IDS.map(() => REST_LEVEL);
    setScales(barRefs.current, levels);
    setScales(playedBarRefs.current, levels);
  }, [recording, reviewing]);

  useEffect(() => {
    if (!recording) return;
    setSeconds(0);
    startedAtRef.current = Date.now();
    const id = setInterval(() => {
      setSeconds(Math.floor((Date.now() - startedAtRef.current) / 1000));
    }, 250);
    return () => clearInterval(id);
  }, [recording]);

  useEffect(() => {
    const played = playedRef.current;
    if (!(playing && played)) {
      if (audioElRef.current) {
        audioElRef.current.pause();
        audioElRef.current.currentTime = 0;
      }
      return;
    }
    if (playbackUrl) {
      const audio = new Audio(playbackUrl);
      audioElRef.current = audio;
      void audio.play().catch(() => undefined);
    }
    const length = Math.max(duration, 1) * 1000;
    const startedAt = performance.now();
    let frame = 0;
    let shownSecond = -1;
    const tick = (now: number) => {
      const progress = Math.min((now - startedAt) / length, 1);
      played.style.clipPath = `inset(0 ${((1 - progress) * 100).toFixed(2)}% 0 0)`;
      const position = progress * Math.max(duration, 1);
      if (Math.floor(position) !== shownSecond || progress >= 1) {
        shownSecond = Math.floor(position);
        setPlayhead(Math.max(position, Number.EPSILON));
      }
      if (progress < 1) {
        frame = requestAnimationFrame(tick);
      } else {
        setPlaying(false);
      }
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      if (audioElRef.current) {
        audioElRef.current.pause();
      }
    };
  }, [playing, duration, playbackUrl]);

  const startRecording = () => {
    setPlaying(false);
    setMode("recording");
    onListeningChange?.(true);
  };

  const stopRecording = () => {
    const taken = Math.max(
      (Date.now() - startedAtRef.current) / 1000,
      takeRef.current.length * (SAMPLE_MS / 1000)
    );
    setDuration(taken);
    setPlayhead(0);
    if (playedRef.current) {
      playedRef.current.style.clipPath = "inset(0 100% 0 0)";
    }
    setMode("review");
    onListeningChange?.(false);
    onStop?.(taken);
  };

  const finish = (sent: boolean) => {
    setPlaying(false);
    setMode("idle");
    mainRef.current?.focus();
    if (sent) {
      onSend?.(duration);
    } else {
      onDiscard?.();
    }
  };

  const togglePlay = () => {
    if (!playing && playedRef.current) {
      playedRef.current.style.clipPath = "inset(0 100% 0 0)";
    }
    setPlaying((p) => !p);
  };

  const handleMainClick = () => {
    if (externalRecording || busy) return;
    if (mode === "recording") {
      stopRecording();
    } else if (mode === "review") {
      togglePlay();
    } else {
      startRecording();
    }
  };

  const faces: Record<Face, boolean> = {
    mic: !recording && !reviewing,
    stop: recording,
    play: reviewing && !playing,
    pause: reviewing && playing,
  };
  const timerValue = timerText(
    recording ? "recording" : reviewing ? "review" : "idle",
    seconds,
    duration,
    playing,
    playhead
  );

  return (
    <div className={cn("w-full py-2", className)} ref={rootRef}>
      <div className="relative mx-auto flex w-full max-w-xl flex-col items-center gap-2.5">
        <div className="relative">
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 rounded-full bg-red-500/15 opacity-0 dark:bg-red-400/20"
            ref={ringRef}
          />
          <button
            aria-label={mainLabelFor(mode, playing)}
            aria-pressed={recording}
            className={cn(
              "relative flex h-16 w-16 items-center justify-center rounded-full transition-colors duration-150 ease-out cursor-pointer",
              "outline-hidden focus-visible:ring-2 focus-visible:ring-black/20 dark:focus-visible:ring-white/30",
              !recording &&
                !reviewing &&
                "ring-1 ring-black/[0.08] hover:bg-black/5 dark:ring-white/15 dark:hover:bg-white/5",
              recording && "bg-red-500/15 dark:bg-red-400/20",
              reviewing && "bg-black/5 dark:bg-white/5"
            )}
            onClick={handleMainClick}
            ref={mainRef}
            type="button"
          >
            <ButtonFaces visible={faces} />
          </button>
        </div>

        <span
          className={cn(
            "relative font-mono text-sm tabular-nums transition-colors duration-300",
            !recording && !reviewing
              ? "text-black/30 dark:text-white/35"
              : "text-black/75 dark:text-white/80"
          )}
        >
          <span
            aria-hidden="true"
            className={cn(
              "absolute top-1/2 right-full mr-2 size-1.5 -translate-y-1/2 rounded-full bg-red-500 transition-opacity duration-150",
              recording ? "opacity-100" : "opacity-0"
            )}
          />
          {timerValue}
        </span>

        <div
          aria-hidden="true"
          className="relative h-8 w-60 overflow-hidden"
          style={{
            maskImage: recording ? EDGE_MASK : undefined,
            WebkitMaskImage: recording ? EDGE_MASK : undefined,
          }}
        >
          <div className="flex h-full items-center gap-[2px]" ref={rowRef}>
            {BAR_IDS.map((id, i) => (
              <span
                className={cn(
                  "h-full w-[3px] shrink-0 rounded-full",
                  recording
                    ? "bg-black/70 dark:bg-white/75"
                    : "bg-black/15 transition-transform duration-500 motion-reduce:transition-none dark:bg-white/15"
                )}
                key={id}
                ref={(el) => {
                  barRefs.current[i] = el;
                }}
                style={{
                  transform: `scaleY(${REST_LEVEL})`,
                  transitionDelay: recording
                    ? undefined
                    : `${(BAR_COUNT - i) * 6}ms`,
                  transitionTimingFunction: EASE_OUT,
                }}
              />
            ))}
          </div>
          <div
            className={cn(
              "absolute inset-0 flex items-center gap-[2px] transition-opacity duration-200",
              reviewing ? "opacity-100" : "opacity-0"
            )}
            ref={playedRef}
            style={{ clipPath: "inset(0 100% 0 0)" }}
          >
            {BAR_IDS.map((id, i) => (
              <span
                className="h-full w-[3px] shrink-0 rounded-full bg-black/80 dark:bg-white/85"
                key={id}
                ref={(el) => {
                  playedBarRefs.current[i] = el;
                }}
                style={{ transform: `scaleY(${REST_LEVEL})` }}
              />
            ))}
          </div>
        </div>

        <div className="relative flex h-7 items-center justify-center">
          <AnimatePresence initial={false} mode="popLayout">
            {reviewing ? (
              <ReviewActions
                key="actions"
                busy={busy}
                onDiscard={() => finish(false)}
                onSend={() => finish(true)}
              />
            ) : (
              <motion.span
                animate={{ opacity: 1, filter: "blur(0px)" }}
                className="text-black/60 text-xs dark:text-white/60"
                exit={{ opacity: 0, filter: "blur(2px)" }}
                initial={{ opacity: 0, filter: "blur(2px)" }}
                key="caption"
                transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
              >
                {caption ??
                  (externalRecording
                    ? "Watch mic listening..."
                    : recording
                      ? "Listening..."
                      : "Click to speak")}
              </motion.span>
            )}
          </AnimatePresence>
        </div>
      </div>
    </div>
  );
}
