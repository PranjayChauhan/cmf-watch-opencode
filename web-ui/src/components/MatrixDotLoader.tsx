import type { CSSProperties } from "react";
import { cn } from "@/lib/utils";

export type MatrixVariant = "twinkle" | "scan" | "orbit" | "pulse";

const CORNERS = new Set([0, 3, 12, 15]);
const RING = [1, 2, 7, 11, 14, 13, 8, 4];
const INNER = new Set([5, 6, 9, 10]);
const TWINKLE = [7, 2, 11, 5, 14, 9, 0, 12, 3, 15, 6, 10, 13, 1, 8, 4];

interface MatrixDotLoaderProps {
  variant?: MatrixVariant;
  rounded?: boolean;
  cycleMs?: number;
  dotPx?: number;
  gapPx?: number;
  className?: string;
}

/**
 * Exact `transitions.dev` Matrix Dot Loader (4x4 grid of dots sharing one pulse keyframe
 * driven by per-dot `--d` delay tokens).
 */
export function MatrixDotLoader({
  variant = "twinkle",
  rounded = false,
  cycleMs = 1200,
  dotPx = 4,
  gapPx = 4,
  className,
}: MatrixDotLoaderProps) {
  const containerStyle = {
    "--matrix-cycle": `${cycleMs}ms`,
    "--matrix-dot": `${dotPx}px`,
    "--matrix-gap": `${gapPx}px`,
  } as CSSProperties;

  return (
    <div
      className={cn("t-matrix", className)}
      data-variant={variant}
      data-rounded={rounded ? "true" : undefined}
      style={containerStyle}
      role="status"
      aria-label="Processing"
    >
      {Array.from({ length: 16 }, (_, idx) => {
        if (rounded && CORNERS.has(idx)) {
          return <i key={idx} className="is-gap" />;
        }

        let delay = 0;
        let holdSteady = false;

        if (variant === "scan") {
          delay = Math.round((idx % 4) * (cycleMs / 10));
        } else if (variant === "twinkle") {
          delay = Math.round(TWINKLE[idx] * (cycleMs / 16));
        } else if (variant === "orbit") {
          const k = RING.indexOf(idx);
          if (k !== -1) {
            delay = Math.round(k * (cycleMs / 8));
          } else {
            holdSteady = true;
          }
        } else if (variant === "pulse") {
          const ring = INNER.has(idx) ? 0 : 1;
          delay = Math.round(ring * (cycleMs * 0.16));
        }

        const dotStyle = holdSteady
          ? ({ animation: "none" } as CSSProperties)
          : ({ "--d": String(delay) } as CSSProperties);

        return <i key={idx} style={dotStyle} />;
      })}
    </div>
  );
}
