import type { ReactNode } from "react";

/** The six status tones (DESIGN.md, "Status vocabulary"). `good` and `bad` are the older names for `go` and `stop`. */
export type BadgeTone = "go" | "watch" | "stop" | "info" | "neutral" | "aletheia";

const ALIAS: Record<string, BadgeTone> = { good: "go", bad: "stop" };

/** One shape per tone, so a status never rests on colour alone: check, triangle, octagon, dot, dash, spark. */
const ICON: Record<BadgeTone, ReactNode> = {
  go: <path d="M3 8.5l3 3 7-7" />,
  watch: <path d="M8 2.5l6 11H2z" />,
  stop: <path d="M5.5 2h5L14 5.5v5L10.5 14h-5L2 10.5v-5z" />,
  info: <circle cx="8" cy="8" r="3" />,
  neutral: <path d="M4 8h8" />,
  aletheia: <path d="M8 2v12M2 8h12M4 4l8 8M12 4l-8 8" />,
};

/**
 * A count beside a label (tab counts) when it has no tone; a status when it has one: icon, word and tone together.
 * Pass the word as the child, e.g. from `statusOf()` in lib/v2/status-vocab.
 */
export function Badge({ children, tone }: { children: ReactNode; tone?: BadgeTone | "good" | "bad" }) {
  const k = tone ? ALIAS[tone] ?? (tone as BadgeTone) : undefined;
  return (
    <span className="mx-badge" data-tone={k}>
      {k ? <svg className="mx-badge-i" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true" focusable="false">{ICON[k]}</svg> : null}
      {children}
    </span>
  );
}
