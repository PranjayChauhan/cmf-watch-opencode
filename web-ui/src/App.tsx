import {
  ArrowUp,
  Check,
  Clock,
  Moon,
  ShieldAlert,
  Sparkles,
  Square,
  Sun,
  Watch,
  Wifi,
  X,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { FormEvent, useEffect, useRef, useState } from "react";
import { AIVoice } from "@/components/AIVoice";
import { MatrixDotLoader, type MatrixVariant } from "@/components/MatrixDotLoader";
import { StreamingText } from "@/components/StreamingText";
import { BrowserMicRecorder, type RecordedClip } from "@/lib/audio";
import { cn } from "@/lib/utils";

interface PendingPermission {
  permission_id: string;
  session_id: string;
  tool: string;
  summary: string;
}

interface DraftPrompt {
  draft_id: string;
  text: string;
}

interface PromptResult {
  result_id: string;
  prompt: string;
  text: string;
  session_id: string | null;
  status: "streaming" | "done" | "error";
  created_at: number;
}

interface BridgeSnapshot {
  bridge: string;
  agent: string;
  status: "idle" | "running" | "done" | "error";
  status_message: string;
  active_session_id: string | null;
  sse_connected: boolean;
  watch_transport: string;
  recording: boolean;
  draft: DraftPrompt | null;
  pending_permissions: PendingPermission[];
  streaming_result: PromptResult | null;
  latest_result: PromptResult | null;
  history: PromptResult[];
}

const MATRIX_VARIANTS: MatrixVariant[] = ["twinkle", "scan", "orbit", "pulse"];

function formatClock(ts: number): string {
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export default function App() {
  const [snap, setSnap] = useState<BridgeSnapshot | null>(null);
  const [selectedResultId, setSelectedResultId] = useState<string | null>(null);
  const [promptInput, setPromptInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [micLevel, setMicLevel] = useState<number | undefined>(undefined);
  const [clip, setClip] = useState<RecordedClip | null>(null);
  const [matrixIdx, setMatrixIdx] = useState(0);
  const [dark, setDark] = useState(true);

  const recorderRef = useRef(new BrowserMicRecorder());

  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute("data-theme", dark ? "dark" : "light");
    root.classList.toggle("dark", dark);
  }, [dark]);

  // Real-time SSE connection to FastAPI Bridge (/api/ui/events)
  useEffect(() => {
    let es: EventSource | null = null;
    let retryTimer: number | undefined;
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      es = new EventSource("/api/ui/events");

      es.addEventListener("snapshot", (ev) => {
        try {
          const data: BridgeSnapshot = JSON.parse(ev.data);
          setSnap(data);
        } catch {
          // ignore malformed frame
        }
      });

      es.addEventListener("status", (ev) => {
        try {
          const d = JSON.parse(ev.data);
          setSnap((prev) =>
            prev
              ? {
                  ...prev,
                  status: d.status,
                  status_message: d.message,
                  active_session_id: d.session_id ?? prev.active_session_id,
                }
              : prev
          );
        } catch {
          // ignore
        }
      });

      es.addEventListener("sse", (ev) => {
        try {
          const d = JSON.parse(ev.data);
          setSnap((prev) => (prev ? { ...prev, sse_connected: d.sse_connected } : prev));
        } catch {
          // ignore
        }
      });

      es.addEventListener("recording", (ev) => {
        try {
          const d = JSON.parse(ev.data);
          setSnap((prev) => (prev ? { ...prev, recording: Boolean(d.recording) } : prev));
        } catch {
          // ignore
        }
      });

      es.addEventListener("draft", (ev) => {
        try {
          const d = JSON.parse(ev.data);
          setSnap((prev) => (prev ? { ...prev, draft: d.draft ?? null } : prev));
        } catch {
          // ignore
        }
      });

      es.addEventListener("permission", (ev) => {
        try {
          const d = JSON.parse(ev.data);
          setSnap((prev) =>
            prev ? { ...prev, pending_permissions: d.pending ?? [] } : prev
          );
        } catch {
          // ignore
        }
      });

      es.addEventListener("result_start", (ev) => {
        try {
          const r: PromptResult = JSON.parse(ev.data);
          setSelectedResultId(null);
          setSnap((prev) => (prev ? { ...prev, streaming_result: r } : prev));
        } catch {
          // ignore
        }
      });

      es.addEventListener("result_delta", (ev) => {
        try {
          const d = JSON.parse(ev.data);
          setSnap((prev) => {
            if (!prev) return prev;
            const cur = prev.streaming_result;
            const updated: PromptResult = cur
              ? { ...cur, text: d.text }
              : {
                  result_id: d.result_id,
                  prompt: "",
                  text: d.text,
                  session_id: prev.active_session_id,
                  status: "streaming",
                  created_at: Date.now() / 1000,
                };
            return { ...prev, streaming_result: updated };
          });
        } catch {
          // ignore
        }
      });

      es.addEventListener("result_done", (ev) => {
        try {
          const r: PromptResult = JSON.parse(ev.data);
          setSelectedResultId(r.result_id);
          setSnap((prev) => {
            if (!prev) return prev;
            const rest = prev.history.filter((x) => x.result_id !== r.result_id);
            return {
              ...prev,
              streaming_result: null,
              latest_result: r,
              history: [r, ...rest].slice(0, 25),
            };
          });
        } catch {
          // ignore
        }
      });

      es.onerror = () => {
        es?.close();
        if (!disposed) {
          retryTimer = window.setTimeout(connect, 2000);
        }
      };
    };

    connect();
    return () => {
      disposed = true;
      window.clearTimeout(retryTimer);
      es?.close();
    };
  }, []);

  const submitPrompt = async (text: string) => {
    const clean = text.trim();
    if (!clean || submitting) return;
    setSubmitting(true);
    setVoiceError(null);
    try {
      const resp = await fetch("/api/ui/prompt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: clean }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        setVoiceError(err.detail || "Failed to submit prompt");
      } else {
        setPromptInput("");
      }
    } catch {
      setVoiceError("Bridge unreachable");
    } finally {
      setSubmitting(false);
    }
  };

  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitPrompt(promptInput);
  };

  const handleAbort = async () => {
    await fetch("/api/ui/abort", { method: "POST" }).catch(() => undefined);
  };

  const handlePermission = async (id: string, approve: boolean) => {
    const action = approve ? "approve" : "reject";
    await fetch(`/api/ui/permissions/${encodeURIComponent(id)}/${action}`, {
      method: "POST",
    }).catch(() => undefined);
  };

  const handleListeningChange = async (listening: boolean) => {
    setVoiceError(null);
    if (listening) {
      if (clip) {
        URL.revokeObjectURL(clip.url);
        setClip(null);
      }
      const ok = await recorderRef.current.start((lvl) => setMicLevel(lvl));
      if (!ok) {
        // Fallback to simulated waveform when browser mic permission is unavailable
        setMicLevel(undefined);
      }
    } else {
      const recorded = recorderRef.current.stop();
      setMicLevel(undefined);
      setClip(recorded);
    }
  };

  const handleVoiceSend = async () => {
    if (!clip) {
      setVoiceError("No microphone audio captured. Allow mic access or type below.");
      return;
    }
    setTranscribing(true);
    setVoiceError(null);
    try {
      const resp = await fetch("/api/ui/voice-transcribe", {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: clip.wavBlob,
      });
      const data = await resp.json().catch(() => ({ text: "" }));
      const transcript = (data.text || "").trim();
      if (!transcript) {
        setVoiceError("No speech detected in clip.");
      } else {
        await submitPrompt(transcript);
      }
    } catch {
      setVoiceError("Voice transcription failed.");
    } finally {
      URL.revokeObjectURL(clip.url);
      setClip(null);
      setTranscribing(false);
    }
  };

  const handleVoiceDiscard = () => {
    recorderRef.current.cancel();
    if (clip) {
      URL.revokeObjectURL(clip.url);
      setClip(null);
    }
    setVoiceError(null);
  };

  const isRunning = snap?.status === "running";
  const activeResult: PromptResult | null =
    snap?.streaming_result ??
    (selectedResultId
      ? snap?.history.find((h) => h.result_id === selectedResultId) ?? snap?.latest_result ?? null
      : snap?.latest_result ?? null);

  const matrixVariant = MATRIX_VARIANTS[matrixIdx % MATRIX_VARIANTS.length];

  return (
    <div className="min-h-screen bg-[var(--stage-bg)] text-[var(--stage-fg)] transition-colors duration-200">
      {/* Top Studio Bar */}
      <header className="sticky top-0 z-20 border-b border-[var(--stage-border)] bg-[var(--stage-bg)]/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex size-8 items-center justify-center rounded-lg border border-[var(--stage-border)] bg-[var(--stage-surface)] font-mono text-xs font-semibold tracking-tight">
              OC
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-semibold tracking-tight">OpenCode</h1>
                <span className="rounded-full border border-[var(--stage-border)] bg-[var(--stage-surface)] px-2 py-0.5 font-mono text-[10px] text-[var(--stage-muted)]">
                  Watch + Companion
                </span>
              </div>
              <p className="text-[11px] text-[var(--stage-muted)]">
                CMF Watch Pro 2 &middot; Live SSE &middot; transitions.dev &middot; Kokonut UI
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <StatusPill
              icon={<Wifi className="size-3" />}
              label={snap?.sse_connected ? "SSE Live" : "SSE Offline"}
              ok={Boolean(snap?.sse_connected)}
            />
            <StatusPill
              icon={<Watch className="size-3" />}
              label={
                snap?.watch_transport === "wp2apps_ble"
                  ? "Watch BLE"
                  : snap?.watch_transport ?? "Bridge"
              }
              ok={snap?.agent === "ok"}
            />
            <button
              type="button"
              onClick={() => setDark((d) => !d)}
              aria-label="Toggle theme"
              className="flex size-8 items-center justify-center rounded-full border border-[var(--stage-border)] bg-[var(--stage-surface)] text-[var(--stage-muted)] transition-colors hover:text-[var(--stage-fg)] cursor-pointer"
            >
              {dark ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto flex max-w-6xl flex-col gap-5 px-5 py-6">
        {/* Pending Permission Approval Banner */}
        <AnimatePresence>
          {snap?.pending_permissions && snap.pending_permissions.length > 0 && (
            <motion.section
              initial={{ opacity: 0, y: -8, filter: "blur(4px)" }}
              animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
              exit={{ opacity: 0, y: -8, filter: "blur(4px)" }}
              transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
              className="rounded-2xl border border-amber-500/30 bg-amber-500/10 p-4"
            >
              {snap.pending_permissions.map((perm) => (
                <div
                  key={perm.permission_id}
                  className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center"
                >
                  <div className="flex items-start gap-3">
                    <ShieldAlert className="mt-0.5 size-5 shrink-0 text-amber-400" />
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold uppercase tracking-wider text-amber-400">
                          Approval Required
                        </span>
                        <span className="rounded bg-black/20 px-1.5 py-0.5 font-mono text-[11px]">
                          {perm.tool}
                        </span>
                      </div>
                      <p className="mt-0.5 text-sm text-[var(--stage-fg)]">
                        {perm.summary}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handlePermission(perm.permission_id, false)}
                      className="inline-flex h-8 items-center gap-1.5 rounded-full border border-red-400/30 bg-red-500/15 px-3.5 text-xs font-medium text-red-300 transition hover:bg-red-500/25 cursor-pointer"
                    >
                      <X className="size-3.5" />
                      Reject
                    </button>
                    <button
                      type="button"
                      onClick={() => handlePermission(perm.permission_id, true)}
                      className="inline-flex h-8 items-center gap-1.5 rounded-full bg-emerald-400 px-3.5 text-xs font-semibold text-zinc-950 transition hover:bg-emerald-300 cursor-pointer"
                    >
                      <Check className="size-3.5" />
                      Approve Once
                    </button>
                  </div>
                </div>
              ))}
            </motion.section>
          )}
        </AnimatePresence>

        {/* Main 2-Column Studio Grid */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* LEFT: Matrix Status Stage + Kokonut AI Voice & Prompt Input */}
          <div className="flex flex-col gap-5 lg:col-span-5">
            {/* Live Agent Status + Matrix Dot Loader Card */}
            <section className="relative overflow-hidden rounded-2xl border border-[var(--stage-border)] bg-[var(--stage-surface)] p-5">
              <div className="flex items-center justify-between">
                <span className="font-mono text-[11px] uppercase tracking-wider text-[var(--stage-muted)]">
                  Agent Activity
                </span>
                <button
                  type="button"
                  onClick={() => setMatrixIdx((i) => i + 1)}
                  title="Cycle Matrix dot loader pattern"
                  className="rounded-full border border-[var(--stage-border)] px-2 py-0.5 font-mono text-[10px] text-[var(--stage-muted)] transition hover:text-[var(--stage-fg)] cursor-pointer"
                >
                  matrix:{matrixVariant}
                </button>
              </div>

              <div className="mt-5 flex items-center justify-between gap-4">
                <div className="flex items-center gap-4">
                  <div
                    className={cn(
                      "flex size-12 items-center justify-center rounded-xl border border-[var(--stage-border)] bg-[var(--stage-bg)] transition-opacity",
                      isRunning ? "opacity-100" : "opacity-55"
                    )}
                  >
                    {isRunning ? (
                      <MatrixDotLoader variant={matrixVariant} dotPx={4} gapPx={3} />
                    ) : (
                      <Sparkles className="size-5 text-[var(--stage-muted)]" />
                    )}
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-base font-medium tracking-tight">
                        {snap?.status_message || "Ready"}
                      </span>
                    </div>
                    <p className="mt-0.5 font-mono text-[11px] text-[var(--stage-muted)]">
                      {snap?.active_session_id
                        ? `Session ${snap.active_session_id.slice(0, 14)}…`
                        : "Waiting for first prompt"}
                    </p>
                  </div>
                </div>

                {isRunning && (
                  <button
                    type="button"
                    onClick={handleAbort}
                    className="inline-flex h-8 items-center gap-1.5 rounded-full border border-red-400/30 bg-red-500/15 px-3 text-xs font-medium text-red-400 transition hover:bg-red-500/25 cursor-pointer"
                  >
                    <Square className="size-3 fill-current" />
                    Abort
                  </button>
                )}
              </div>

              {/* Watch Voice Draft Mirror */}
              <AnimatePresence>
                {snap?.draft && (
                  <motion.div
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: "auto" }}
                    exit={{ opacity: 0, height: 0 }}
                    className="mt-4 overflow-hidden rounded-xl border border-[var(--stage-border)] bg-[var(--stage-bg)] p-3"
                  >
                    <span className="font-mono text-[10px] uppercase tracking-wider text-emerald-400">
                      Watch Voice Draft
                    </span>
                    <p className="mt-1 text-sm text-[var(--stage-fg)]">{snap.draft.text}</p>
                  </motion.div>
                )}
              </AnimatePresence>
            </section>

            {/* Kokonut UI AI Voice + Prompt Composer Card */}
            <section className="rounded-2xl border border-[var(--stage-border)] bg-[var(--stage-surface)] p-5">
              <div className="flex items-center justify-between">
                <span className="font-mono text-[11px] uppercase tracking-wider text-[var(--stage-muted)]">
                  Voice &amp; Prompt
                </span>
                <span className="font-mono text-[10px] text-[var(--stage-muted)]">
                  {snap?.recording ? "Watch Mic Active" : "Local Whisper tiny.en"}
                </span>
              </div>

              <div className="mt-3">
                <AIVoice
                  level={micLevel}
                  externalRecording={Boolean(snap?.recording)}
                  busy={transcribing}
                  playbackUrl={clip?.url ?? null}
                  onListeningChange={(listening) => void handleListeningChange(listening)}
                  onSend={() => void handleVoiceSend()}
                  onDiscard={handleVoiceDiscard}
                />
              </div>

              {voiceError && (
                <p className="mt-1 text-center text-xs text-red-400">{voiceError}</p>
              )}

              <form onSubmit={handleFormSubmit} className="mt-4">
                <div className="flex items-center gap-2 rounded-full border border-[var(--stage-border)] bg-[var(--stage-bg)] p-1.5 pl-4 focus-within:border-white/25">
                  <input
                    type="text"
                    value={promptInput}
                    onChange={(e) => setPromptInput(e.target.value)}
                    placeholder="Ask OpenCode anything..."
                    className="w-full bg-transparent text-sm text-[var(--stage-fg)] placeholder:text-[var(--stage-muted)] focus:outline-hidden"
                  />
                  <button
                    type="submit"
                    disabled={submitting || !promptInput.trim()}
                    aria-label="Send prompt"
                    className="flex size-8 shrink-0 items-center justify-center rounded-full bg-[var(--stage-fg)] text-[var(--stage-bg)] transition hover:opacity-85 disabled:opacity-35 cursor-pointer"
                  >
                    <ArrowUp className="size-4" />
                  </button>
                </div>
              </form>
            </section>
          </div>

          {/* RIGHT: Hero Streaming Text Results Card + History */}
          <div className="flex flex-col gap-5 lg:col-span-7">
            <section className="flex min-h-[360px] flex-col justify-between rounded-2xl border border-[var(--stage-border)] bg-[var(--stage-surface)] p-6">
              <div>
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[11px] uppercase tracking-wider text-[var(--stage-muted)]">
                      Prompt Result
                    </span>
                    {activeResult?.status === "streaming" && (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/25 bg-emerald-400/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400">
                        <span className="size-1.5 animate-pulse rounded-full bg-emerald-400" />
                        Streaming
                      </span>
                    )}
                  </div>
                  {activeResult?.created_at ? (
                    <span className="inline-flex items-center gap-1 font-mono text-[11px] text-[var(--stage-muted)]">
                      <Clock className="size-3" />
                      {formatClock(activeResult.created_at)}
                    </span>
                  ) : null}
                </div>

                {activeResult?.prompt && (
                  <div className="mt-4 rounded-xl border border-[var(--stage-border)] bg-[var(--stage-bg)] px-3.5 py-2.5">
                    <span className="font-mono text-[10px] uppercase tracking-wider text-[var(--stage-muted)]">
                      Prompt
                    </span>
                    <p className="mt-0.5 text-sm font-medium text-[var(--stage-fg)]">
                      {activeResult.prompt}
                    </p>
                  </div>
                )}

                <div className="mt-5">
                  {activeResult && activeResult.text ? (
                    <StreamingText
                      text={activeResult.text}
                      resultKey={activeResult.result_id}
                      isStreaming={activeResult.status === "streaming"}
                    />
                  ) : isRunning ? (
                    <div className="flex flex-col items-center justify-center gap-4 py-14 text-center">
                      <MatrixDotLoader variant={matrixVariant} dotPx={5} gapPx={5} />
                      <p className="text-sm text-[var(--stage-muted)]">
                        {snap?.status_message || "Thinking..."}
                      </p>
                    </div>
                  ) : (
                    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
                      <p className="text-sm font-medium text-[var(--stage-fg)]">
                        No result yet
                      </p>
                      <p className="max-w-xs text-xs text-[var(--stage-muted)]">
                        Speak from your CMF Watch Pro 2 or click the mic button to send a prompt.
                        OpenCode&apos;s answer will stream here and to your watch automatically.
                      </p>
                    </div>
                  )}
                </div>
              </div>
            </section>

            {/* Recent Results History */}
            {snap?.history && snap.history.length > 0 && (
              <section className="rounded-2xl border border-[var(--stage-border)] bg-[var(--stage-surface)] p-5">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-[11px] uppercase tracking-wider text-[var(--stage-muted)]">
                    Recent Results ({snap.history.length})
                  </span>
                </div>
                <div className="mt-3 flex flex-col gap-2">
                  {snap.history.slice(0, 6).map((item) => {
                    const isSelected = activeResult?.result_id === item.result_id;
                    return (
                      <button
                        key={item.result_id}
                        type="button"
                        onClick={() => setSelectedResultId(item.result_id)}
                        className={cn(
                          "flex flex-col gap-1 rounded-xl border px-3.5 py-2.5 text-left transition cursor-pointer",
                          isSelected
                            ? "border-emerald-400/40 bg-emerald-400/5"
                            : "border-[var(--stage-border)] bg-[var(--stage-bg)]/60 hover:border-white/20"
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-xs font-medium text-[var(--stage-fg)]">
                            {item.prompt || "OpenCode response"}
                          </span>
                          <span className="shrink-0 font-mono text-[10px] text-[var(--stage-muted)]">
                            {formatClock(item.created_at)}
                          </span>
                        </div>
                        <p className="line-clamp-2 text-xs text-[var(--stage-muted)]">
                          {item.text}
                        </p>
                      </button>
                    );
                  })}
                </div>
              </section>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}

function StatusPill({
  icon,
  label,
  ok,
}: {
  icon: React.ReactNode;
  label: string;
  ok: boolean;
}) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--stage-border)] bg-[var(--stage-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--stage-muted)]">
      <span
        className={cn(
          "size-1.5 rounded-full",
          ok ? "bg-emerald-400" : "bg-amber-400"
        )}
      />
      {icon}
      <span className="hidden sm:inline">{label}</span>
    </span>
  );
}
