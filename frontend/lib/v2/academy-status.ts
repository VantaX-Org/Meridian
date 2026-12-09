import type { CourseStatus } from "@/lib/api/v2/academy";
import { statusOf } from "@/lib/v2/status-vocab";
import { t } from "@/lib/v2/i18n";

export type BadgeTone = "go" | "watch" | "stop" | "info" | "neutral";

/** A course's state as a badge: the word and tone the screens share. An overdue course that is not passed reads "Overdue". */
export function courseBadge(status: CourseStatus, overdue = false): { tone: BadgeTone; word: string } {
  if (overdue && status !== "passed") return { tone: "stop", word: t("Overdue") };
  if (status === "in_progress") return { tone: "info", word: t("In progress") };
  const s = statusOf(status);
  return { tone: s.tone as BadgeTone, word: s.word };
}

/** A certificate's state as a badge. */
export function certificateBadge(status: "valid" | "superseded" | "expired" | "revoked"): { tone: BadgeTone; word: string } {
  if (status === "valid") return { tone: "go", word: t("Valid") };
  if (status === "superseded") return { tone: "watch", word: t("Superseded") };
  const s = statusOf(status);
  return { tone: s.tone as BadgeTone, word: s.word };
}

/** Minutes as "12 min" or "1 h 5 min". */
export function minutesText(min: number): string {
  const m = Math.max(0, Math.round(min));
  return m < 60 ? t("{n} min", { n: m }) : t("{h} h {m} min", { h: Math.floor(m / 60), m: m % 60 });
}

/** Seconds as m:ss, or h:mm:ss from an hour up. */
export function clock(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
  const two = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${two(m)}:${two(ss)}` : `${m}:${two(ss)}`;
}
