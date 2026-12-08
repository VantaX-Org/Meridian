"use client";
import { t } from "@/lib/v2/i18n";
import type { ReactNode } from "react";

export type RuleSeverity = "critical" | "high" | "medium" | "low";
export interface RuleDraft { field: string; condition: string; value: string; severity: RuleSeverity }
export interface RuleBuilderLabels { field: string; condition: string; value: string; severity: string; dryRun: string; save: string; result: string }

/** Field, condition, value, severity. The dry-run result sits beside the form; the caller supplies it. */
export function RuleBuilder({ draft, onChange, fields, conditions, severities, labels, onDryRun, onSave, result, busy }: {
  draft: RuleDraft; onChange: (d: RuleDraft) => void; fields: { value: string; label: string }[]; conditions: { value: string; label: string }[]; severities: { value: RuleSeverity; label: string }[];
  labels: RuleBuilderLabels; onDryRun: () => void; onSave: () => void; result?: ReactNode; busy?: boolean;
}) {
  const set = <K extends keyof RuleDraft>(k: K, v: RuleDraft[K]) => onChange({ ...draft, [k]: v });
  const ready = draft.field !== "" && draft.condition !== "";
  return (
    <div className="mx-rb">
      <form className="mx-rb-f" onSubmit={(e) => { e.preventDefault(); onDryRun(); }}>
        <label>{labels.field}<select className="mx-input" value={draft.field} onChange={(e) => set("field", e.target.value)}><option value="" />{fields.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></label>
        <label>{labels.condition}<select className="mx-input" value={draft.condition} onChange={(e) => set("condition", e.target.value)}><option value="" />{conditions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></label>
        <label>{labels.value}<input className="mx-input" value={draft.value} onChange={(e) => set("value", e.target.value)} /></label>
        <label>{labels.severity}<select className="mx-input" value={draft.severity} onChange={(e) => set("severity", e.target.value as RuleSeverity)}>{severities.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></label>
        <div className="mx-rb-a">
          <button type="submit" className="mx-btn" data-variant="secondary" disabled={!ready || busy} title={busy ? t("Wait for the last action to finish.") : !ready ? t("Fill in the rule first.") : undefined}>{labels.dryRun}</button>
          <button type="button" className="mx-btn" data-variant="primary" disabled={!ready || busy} title={busy ? t("Wait for the last action to finish.") : !ready ? t("Fill in the rule first.") : undefined} onClick={onSave}>{labels.save}</button>
        </div>
      </form>
      <aside className="mx-rb-r" aria-label={labels.result} aria-live="polite">{result}</aside>
    </div>
  );
}
