import { Check, Copy, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/utils";

function readMs(name: string, fallback: number): number {
  if (typeof window === "undefined") return fallback;
  const raw = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  if (!raw) return fallback;
  const n = parseFloat(raw);
  if (Number.isNaN(n)) return fallback;
  return raw.endsWith("ms") ? n : raw.endsWith("s") ? n * 1000 : n;
}

interface StreamingTextProps {
  text: string;
  /** Unique ID of the result so a new result auto-animates smoothly from word 1. */
  resultKey?: string;
  /** True while OpenCode is still streaming live tokens into `text`. */
  isStreaming?: boolean;
  className?: string;
}

/**
 * Exact `transitions.dev` Streaming Text Remix component:
 * resolves words one by one through a soft cross-blur (`--p30-word-gap: 60ms`,
 * `--p30-word-dur: 300ms`, `--p30-blur: 4px`, `--ease-smooth-out`).
 */
export function StreamingText({
  text,
  resultKey,
  isStreaming = false,
  className,
}: StreamingTextProps) {
  const tokens = useMemo(() => {
    if (!text) return [];
    // Preserve spaces & newlines so paragraphs and inline formatting stay faithful.
    return text.split(/(\s+)/).filter((part) => part.length > 0);
  }, [text]);

  const wordIndices = useMemo(() => {
    const map: number[] = [];
    let w = 0;
    for (const tok of tokens) {
      if (/^\s+$/.test(tok)) {
        map.push(-1);
      } else {
        map.push(w++);
      }
    }
    return { map, totalWords: w };
  }, [tokens]);

  const [shown, setShown] = useState(wordIndices.totalWords);
  const [reset, setReset] = useState(false);
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  const raf = useRef<number | undefined>(undefined);
  const lastKeyRef = useRef<string | undefined>(undefined);

  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
      if (raf.current) cancelAnimationFrame(raf.current);
    },
    []
  );

  const runWordReveal = (total: number) => {
    window.clearTimeout(timer.current);
    if (raf.current) cancelAnimationFrame(raf.current);
    if (total === 0) {
      setShown(0);
      return;
    }
    setReset(true);
    setShown(0);
    raf.current = requestAnimationFrame(() => {
      raf.current = requestAnimationFrame(() => {
        setReset(false);
        const gap = readMs("--p30-word-gap", 60);
        // Cap long multi-paragraph reveals slightly faster after 60 words so results feel snappy.
        const effectiveGap = total > 80 ? Math.max(22, Math.round(gap * 0.5)) : gap;
        const step = (n: number) => {
          if (n > total) return;
          setShown(n);
          timer.current = window.setTimeout(() => step(n + 1), effectiveGap);
        };
        step(1);
      });
    });
  };

  // While live streaming, smoothly reveal each newly arrived word in real time.
  useEffect(() => {
    if (isStreaming) {
      window.clearTimeout(timer.current);
      if (raf.current) cancelAnimationFrame(raf.current);
      setReset(false);
      setShown(wordIndices.totalWords);
      lastKeyRef.current = resultKey;
      return;
    }
    if (resultKey && resultKey !== lastKeyRef.current) {
      lastKeyRef.current = resultKey;
      runWordReveal(wordIndices.totalWords);
    } else if (!resultKey) {
      setShown(wordIndices.totalWords);
    }
  }, [resultKey, isStreaming, wordIndices.totalWords]);

  const handleCopy = async () => {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard may be unavailable in non-secure contexts
    }
  };

  return (
    <div className={cn("flex flex-col gap-4", className)}>
      <div
        className={cn("p30-block", reset && "is-reset")}
        aria-label={text}
      >
        {tokens.map((tok, idx) => {
          const wIdx = wordIndices.map[idx];
          if (wIdx === -1) {
            return <span key={idx}>{tok}</span>;
          }
          return (
            <span
              key={idx}
              aria-hidden="true"
              className={cn("p30-w", wIdx < shown && "is-in")}
            >
              {tok}
            </span>
          );
        })}
      </div>

      {!isStreaming && text.length > 0 && (
        <div className="flex items-center gap-2 pt-1">
          <button
            type="button"
            className="btn-animate"
            onClick={() => runWordReveal(wordIndices.totalWords)}
          >
            <RotateCcw className="size-3.5" aria-hidden="true" />
            Animate
          </button>
          <button
            type="button"
            className="btn-animate"
            onClick={handleCopy}
          >
            {copied ? (
              <>
                <Check className="size-3.5 text-emerald-400" aria-hidden="true" />
                Copied
              </>
            ) : (
              <>
                <Copy className="size-3.5" aria-hidden="true" />
                Copy
              </>
            )}
          </button>
        </div>
      )}
    </div>
  );
}
