"use client";

import "@/ui/screens/rules/w5.css";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { acceptBulk, decideAttrs, type AttrItem, type AttrOutcome } from "@/lib/api/v2/attributes";
import { errorSentence } from "@/lib/api/v2/client";
import { reviewOf409 } from "@/lib/api/v2/rule-gate";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Button, Chip, EmptyState, ErrorState, Field, FieldChip, Input, Skeleton, TextSpan, useSheet, useToast } from "@/ui/kit";
import { useAttrItems, useAttrStatus } from "./attrQueries";
import { confidenceText, outcomeText, spanOf, valueText } from "./attrText";

const OUTCOMES: AttrOutcome[] = ["proposed", "review", "conflict", "ambiguous", "unit_unknown"];

/** One found value: where it came from with the span marked, how sure it is, and Accept, Correct or Not this. */
export function AttributeRow({ item, allowed, busy, onDecide }: { item: AttrItem; allowed: boolean; busy: boolean; onDecide: (action: "accept" | "correct" | "reject", corrected?: { value: string; unit: string | null }) => void }) {
  const [fix, setFix] = useState(false);
  const [value, setValue] = useState(item.value);
  const [unit, setUnit] = useState(item.unit ?? "");
  const why = !allowed ? roleReason("edit") : undefined;
  const sp = spanOf(item);
  return (
    <li className="w5-item">
      <span className="w5-mono">{item.object_key}</span>
      <span><FieldChip code={item.target} description={item.target_name ?? undefined} /> <strong>{valueText(item)}</strong> <span className="mx-muted">{outcomeText(item.outcome)}</span></span>
      <span className="mx-muted">{confidenceText(item)}</span>
      <TextSpan text={sp.text} start={sp.start} end={sp.end} label={t("Source text of {key}", { key: item.object_key })} />
      {item.existing_value ? <span className="mx-muted">{t("The text says {x}; SAP holds {y}.", { x: valueText(item), y: item.existing_value })}</span> : null}
      {fix ? (
        <span className="w5-verdicts">
          <Field label={t("Value")}><Input value={value} onChange={(e) => setValue(e.target.value)} /></Field>
          <Field label={t("Unit")}><Input value={unit} onChange={(e) => setUnit(e.target.value)} /></Field>
          <Button variant="primary" disabled={!allowed || busy || !value.trim()} title={why} onClick={() => onDecide("correct", { value: value.trim(), unit: unit.trim() || null })}>{t("Save correction")}</Button>
          <Button variant="ghost" onClick={() => setFix(false)}>{t("Cancel")}</Button>
        </span>
      ) : (
        <span className="w5-verdicts">
          <Button variant="secondary" disabled={!allowed || busy} title={why} onClick={() => onDecide("accept")}>{t("Accept")}</Button>
          <Button variant="secondary" disabled={!allowed || busy} title={why} onClick={() => setFix(true)}>{t("Correct")}</Button>
          <Button variant="ghost" disabled={!allowed || busy} title={why} onClick={() => onDecide("reject")}>{t("Not this")}</Button>
        </span>
      )}
    </li>
  );
}

function Body({ module, runId }: { module: string; runId: string }) {
  const [outcome, setOutcome] = useState<AttrOutcome | null>(null);
  const [target, setTarget] = useState<string | null>(null);
  const q = useAttrItems(runId, { ...(outcome ? { outcome } : {}), ...(target ? { target } : {}) });
  const status = useAttrStatus();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const allowed = can("edit");
  const refresh = () => qc.invalidateQueries({ queryKey: ["attrs"] });
  const decide = useMutation({
    mutationFn: (a: { id: string; action: "accept" | "correct" | "reject"; corrected?: { value: string; unit: string | null } }) => decideAttrs({ ids: [a.id], action: a.action, corrected: a.corrected ?? null }),
    onSuccess: (r) => { void refresh(); if (r.skipped.length) toast(r.skipped[0].reason, "bad"); },
    onError: (e) => toast(errorSentence(e, t("The decision was not saved.")), "bad"),
  });
  const bulk = useMutation({
    mutationFn: (a: { target: string; method: string }) => acceptBulk(runId, a.target, a.method),
    onSuccess: (r) => { void refresh(); toast(t("{n} values accepted", { n: r.accepted }), "good"); },
    onError: (e) => { const r = reviewOf409(e); if (r) sheet.open("rule-gate-review", { id: r.id }); else toast(errorSentence(e, t("The values could not be accepted.")), "bad"); },
  });
  const missing = status.data?.missing_tables ?? [];
  if (missing.length) return <EmptyState heading={t("Classification tables are not in this extraction")} body={t("Missing: {tables}. Extract them, then run it again.", { tables: missing.join(", ") })} />;
  if (q.isLoading) return <Skeleton lines={5} label={t("Loading attributes")} />;
  if (q.isError) return <ErrorState heading={t("The attributes could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const items = q.data?.items ?? [];
  const targets = [...new Map(items.map((i) => [i.target, i.target_name ?? i.target])).entries()];
  const proposed = items.filter((i) => i.outcome === "proposed" && i.target_kind === "characteristic");
  return (
    <div className="mx-col">
      <h2 className="mx-card-t">{t("Attributes found in text")}</h2>
      <div className="mx-row" role="group" aria-label={t("Filter by outcome")}>
        <Chip selected={!outcome} onClick={() => setOutcome(null)}>{t("All")}</Chip>
        {OUTCOMES.map((o) => <Chip key={o} selected={outcome === o} onClick={() => setOutcome(o)}>{outcomeText(o)}</Chip>)}
      </div>
      <div className="mx-row" role="group" aria-label={t("Filter by characteristic")}>
        <Chip selected={!target} onClick={() => setTarget(null)}>{t("All characteristics")}</Chip>
        {targets.map(([k, name]) => <Chip key={k} selected={target === k} onClick={() => setTarget(k)}>{name}</Chip>)}
      </div>
      {target && proposed.length ? (
        <Button variant="secondary" disabled={!can("approve") || bulk.isPending} title={can("approve") ? undefined : roleReason("approve")} onClick={() => bulk.mutate({ target, method: proposed[0].method })}>{t("Accept all ready values for {name}", { name: proposed[0].target_name ?? target })}</Button>
      ) : null}
      {items.length ? <ul className="mx-list" aria-label={t("Attributes found in text")}>{items.map((i) => <AttributeRow key={i.id} item={i} allowed={allowed} busy={decide.isPending} onDecide={(action, corrected) => decide.mutate({ id: i.id, action, corrected })} />)}</ul>
        : <EmptyState heading={t("Nothing found in text yet")} body={t("Run it after an extraction that includes classification.")} />}
      <span hidden>{module}</span>
    </div>
  );
}

/** The review sheet: every value found in text that waits for a person, newest run of one object. */
export function AttributeReviewSheet({ arg }: { arg: { module: string; runId: string } }) {
  return <Body key={arg.runId} module={arg.module} runId={arg.runId} />;
}
