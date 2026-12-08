"use client";

import { useId } from "react";
import type { Answers, Question } from "@/lib/api/v2/academy";
import { t } from "@/lib/v2/i18n";
import { Button } from "@/ui/kit";

type Value = Answers[string] | undefined;

/** True when the question has an answer worth saving. */
export const isAnswered = (q: Question, v: Value): boolean => (q.kind === "multi" || q.kind === "order" ? Array.isArray(v) && v.length > 0 : typeof v === "string" && v !== "");

/** The ids in the order the learner sees them: their order, then any option they have not placed. */
export const orderedIds = (q: Question, v: Value): string[] => {
  const mine = Array.isArray(v) ? v.filter((id) => q.options.some((o) => o.id === id)) : [];
  return [...mine, ...q.options.map((o) => o.id).filter((id) => !mine.includes(id))];
};

/** Moves item `i` one place; out of range returns the list unchanged. */
export function move(ids: string[], i: number, by: -1 | 1): string[] {
  const j = i + by;
  if (j < 0 || j >= ids.length) return ids;
  const next = [...ids];
  [next[i], next[j]] = [next[j], next[i]];
  return next;
}

/**
 * One question. Single and scenario are a radio group, multi is a checkbox group, order is a list with Move up and Move down
 * buttons (no drag, so the keyboard and a screen reader do the same job). Tab order follows the reading order.
 */
export function QuestionCard({ question, value, onChange, number, total, flagged, onFlag, disabled }: {
  question: Question; value: Value; onChange: (v: string | string[]) => void; number: number; total: number;
  flagged?: boolean; onFlag?: () => void; disabled?: boolean;
}) {
  const name = useId();
  const q = question;
  const text = (id: string) => q.options.find((o) => o.id === id)?.text ?? id;
  let body;
  if (q.kind === "order") {
    const ids = orderedIds(q, value);
    body = (
      <>
        <p className="mx-muted">{t("Put the steps in order. Use Move up and Move down.")}</p>
        <ol className="lr-order">
          {ids.map((id, i) => (
            <li key={id}>
              <span>{text(id)}</span>
              <span className="lr-order-btns">
                <Button variant="ghost" disabled={disabled || i === 0} title={t("Move up")} aria-label={t("Move up: {item}", { item: text(id) })} onClick={() => onChange(move(ids, i, -1))}>{t("Move up")}</Button>
                <Button variant="ghost" disabled={disabled || i === ids.length - 1} title={t("Move down")} aria-label={t("Move down: {item}", { item: text(id) })} onClick={() => onChange(move(ids, i, 1))}>{t("Move down")}</Button>
              </span>
            </li>
          ))}
        </ol>
        {isAnswered(q, value) ? null : <Button variant="secondary" disabled={disabled} title={t("Use the order shown as your answer")} onClick={() => onChange(ids)}>{t("Keep this order")}</Button>}
      </>
    );
  } else if (q.kind === "multi") {
    const picked = Array.isArray(value) ? value : [];
    body = (
      <>
        <p className="mx-muted">{t("Choose all that apply.")}</p>
        {q.options.map((o) => (
          <label key={o.id} className="lr-opt">
            <input type="checkbox" name={name} disabled={disabled} checked={picked.includes(o.id)} onChange={(e) => onChange(e.target.checked ? [...picked, o.id] : picked.filter((x) => x !== o.id))} />
            <span>{o.text}</span>
          </label>
        ))}
      </>
    );
  } else {
    body = q.options.map((o) => (
      <label key={o.id} className="lr-opt">
        <input type="radio" name={name} disabled={disabled} checked={value === o.id} onChange={() => onChange(o.id)} />
        <span>{o.text}</span>
      </label>
    ));
  }
  return (
    <fieldset className="lr-q" data-kind={q.kind}>
      <legend>
        <span className="mx-muted">{t("Question {n} of {total}", { n: number, total })}</span>
        {q.kind === "scenario" ? <span className="lr-q-kind mx-muted">{t("Scenario")}</span> : null}
      </legend>
      <p className="lr-q-prompt">{q.prompt}</p>
      {body}
      {onFlag ? <Button variant="ghost" title={flagged ? t("Remove the flag from this question") : t("Flag this question to come back to it")} aria-pressed={flagged} onClick={onFlag}>{flagged ? t("Flagged") : t("Flag")}</Button> : null}
    </fieldset>
  );
}
