"use client";

import { useEffect, useRef, useState } from "react";
import { clock } from "@/lib/v2/academy-status";
import { t } from "@/lib/v2/i18n";

export type TimerTone = "go" | "watch" | "stop";
/** Calm above 5 minutes, watch from 5 minutes, stop from 1 minute. */
export const timerTone = (remainingS: number): TimerTone => (remainingS <= 60 ? "stop" : remainingS <= 300 ? "watch" : "go");

/**
 * The exam countdown. The server owns the deadline; this only shows it. The number is silent for assistive tech
 * (a clock that speaks every second is noise): a polite live region says it once at 5 minutes and once at 1 minute.
 */
export function ExamTimer({ expiresAt, onExpire, now = Date.now }: { expiresAt: string | null; onExpire?: () => void; now?: () => number }) {
  const end = expiresAt ? new Date(expiresAt).getTime() : null;
  const left = (): number => (end === null ? Infinity : Math.max(0, Math.ceil((end - now()) / 1000)));
  const [s, setS] = useState(left);
  const fired = useRef(false);
  useEffect(() => {
    if (end === null) return;
    const id = setInterval(() => setS(Math.max(0, Math.ceil((end - now()) / 1000))), 1000);
    return () => clearInterval(id);
  }, [end, now]);
  useEffect(() => {
    if (s === 0 && end !== null && !fired.current) { fired.current = true; onExpire?.(); }
  }, [s, end, onExpire]);
  if (end === null) return null;
  const said = s <= 60 && s > 0 ? t("One minute left.") : s <= 300 && s > 60 ? t("Five minutes left.") : "";
  return (
    <div className="lr-timer" data-tone={timerTone(s)} role="timer" title={t("Time left on this exam")}>
      <span className="lr-timer-n mx-num" aria-hidden="true">{clock(s)}</span>
      <span className="mx-sr">{t("Time left on this exam")}</span>
      <span className="mx-sr" role="status" aria-live="polite">{said}</span>
    </div>
  );
}
