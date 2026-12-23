"use client";

/**
 * Rule precision (feature 7): how often a rule's findings are real, judged by what stewards decided, against a floor the
 * organisation agrees. With no floor nothing is demoted. In shadow mode the screen says nothing was changed. A critical rule
 * is only ever a proposal that needs approval.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { confirmDemotion, dismissDemotion, getRulePrecision, getRulePrecisionOf, restoreDemotion, type PrecisionState, type RulePrecision } from "@/lib/api/v2/rule-precision";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { formatDate } from "@/lib/format";
import { formatModuleName } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, Button, Card, Chip, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, IntervalBar, Skeleton, useSheet, useToast, type Column } from "@/ui/kit";
import { refreshV2, useQ } from "../people/common";
import { stateLabel } from "./Advisory";
import { compactCount, pct } from "./format";

const STATES: PrecisionState[] = ["measured", "unrated", "proposed", "advisory", "shadow"];
const TONE = { measured: "go", unrated: "neutral", proposed: "watch", advisory: "stop", shadow: "info" } as const;

/** Words for the interval bar: nobody has to read colour. */
export const intervalWords = (r: Pick<RulePrecision, "precision" | "wilson_low" | "wilson_high">): string =>
  r.precision == null ? t("Not judged yet") : t("Precision {p}, between {lo} and {hi}", { p: pct(r.precision), lo: pct(r.wilson_low), hi: pct(r.wilson_high) });

type Act = { kind: "restore" | "dismiss"; rule: RulePrecision } | null;

function useDemotionActions() {
  const qc = useQueryClient();
  const toast = useToast();
  const run = useMutation({
    mutationFn: async (v: { kind: "confirm" | "restore" | "dismiss"; checkId: string; note: string }) => {
      const d = await getRulePrecisionOf(v.checkId);
      const live = d.demotions.find((x) => (v.kind === "confirm" ? x.state === "proposed" : v.kind === "restore" ? x.state === "advisory" : x.state === "proposed" || x.state === "shadow"));
      if (!live) throw new Error(t("This rule has nothing to change any more."));
      return v.kind === "confirm" ? confirmDemotion(live.id) : v.kind === "restore" ? restoreDemotion(live.id, v.note) : dismissDemotion(live.id, v.note);
    },
    onSuccess: (_r, v) => { void refreshV2(qc); void qc.invalidateQueries({ queryKey: ["v2"] }); toast(v.kind === "confirm" ? t("The rule is advisory now.") : v.kind === "restore" ? t("The rule is restored.") : t("The proposal was dismissed."), "good"); },
    onError: (e) => toast(errorSentence(e, t("The change was not saved.")), "bad"),
  });
  return run;
}

export function Precision() {
  useInterfaceLang();
  const fx = useFixture();
  const can = useCan();
  const sheet = useSheet();
  const [state, setState] = useState<PrecisionState | null>(null);
  const [ask, setAsk] = useState<Act>(null);
  const [note, setNote] = useState("");
  const [needNote, setNeedNote] = useState(false);
  const q = useQ(["rule-precision"], () => getRulePrecision({ limit: 500 }));
  const act = useDemotionActions();
  const d = q.data;
  const floor = d?.policy.floor ?? null;
  // Nothing is shown as demoted until a floor is agreed.
  const items = (d?.items ?? []).map((r) => (floor == null && (r.state === "proposed" || r.state === "advisory" || r.state === "shadow") ? { ...r, state: (r.rated ? "measured" : "unrated") as PrecisionState } : r));
  const shown = items.filter((r) => !state || r.state === state);
  const shadowN = items.filter((r) => r.state === "shadow").length;
  const close = () => { setAsk(null); setNote(""); setNeedNote(false); };
  const go = () => {
    if (!ask) return;
    if (!note.trim()) { setNeedNote(true); return; }
    act.mutate({ kind: ask.kind, checkId: ask.rule.check_id, note: note.trim() }, { onSettled: close });
  };

  const cols: Column<RulePrecision>[] = [
    { key: "rule", label: t("Rule"), sort: (r) => r.check_id, render: (r) => <FieldChip code={r.check_id} description={r.message ?? ""} /> },
    { key: "obj", label: t("Object"), sort: (r) => r.module, render: (r) => formatModuleName(r.module) },
    { key: "rev", label: t("Revision"), align: "end", sort: (r) => r.revision ?? 0, render: (r) => (r.revision == null ? "" : <code className="mx-code">{r.revision}</code>) },
    { key: "prec", label: t("Precision"), sort: (r) => r.precision ?? -1, render: (r) => <IntervalBar low={r.wilson_low} high={r.wilson_high} point={r.precision} floor={floor} target={d?.policy.target} label={intervalWords(r)} /> },
    { key: "rej", label: t("Judged"), render: (r) => (r.real + r.reject ? t("{reject} of {n} not an issue", { reject: r.reject, n: r.real + r.reject }) : t("Not judged yet")) },
    { key: "act", label: t("People"), align: "end", sort: (r) => r.actors, render: (r) => r.actors },
    { key: "st", label: t("State"), sort: (r) => r.state, render: (r) => (
      <span className="mx-col">
        <Badge tone={TONE[r.state]}>{stateLabel(r.state)}</Badge>
        {r.severity === "critical" && r.state !== "measured" && r.state !== "unrated" ? <span className="mx-muted">{t("Proposal, needs approval")}</span> : null}
      </span>
    ) },
    { key: "open", label: t("To review"), align: "end", sort: (r) => r.open_undecided, render: (r) => (r.open_undecided ? <Button variant="ghost" href={withFixture(`/work/queues?teach=${encodeURIComponent(r.check_id)}`, fx)} title={t("Review its records")}>{compactCount(r.open_undecided)}</Button> : "0") },
    { key: "do", label: "", render: (r) => (
      <span className="mx-chips">
        {r.state === "proposed" ? <Button variant="secondary" disabled={!can("approve") || act.isPending} title={can("approve") ? t("Make the rule advisory") : roleReason("approve")} onClick={() => act.mutate({ kind: "confirm", checkId: r.check_id, note: "" })}>{t("Confirm as advisory")}</Button> : null}
        {r.state === "advisory" ? <Button variant="secondary" disabled={!can("manage_rules")} title={can("manage_rules") ? t("Count the rule in the score again") : roleReason("manage_rules")} onClick={() => setAsk({ kind: "restore", rule: r })}>{t("Restore")}</Button> : null}
        {r.state === "proposed" || r.state === "shadow" ? <Button variant="ghost" disabled={!can("manage_rules")} title={can("manage_rules") ? t("Keep the rule as it is") : roleReason("manage_rules")} onClick={() => setAsk({ kind: "dismiss", rule: r })}>{t("Dismiss")}</Button> : null}
        {r.has_tuning_proposal ? <Button variant="ghost" href={withFixture(`/r/${encodeURIComponent(r.check_id)}?tab=fix`, fx)}>{t("Open tuning proposal")}</Button> : null}
      </span>
    ) },
  ];

  const policy = d ? (floor == null
    ? <p>{t("No precision floor is agreed. Rules are measured and nothing is demoted.")}</p>
    : <p>{t("Floor {floor}, agreed by {name} on {date}", { floor: pct(floor), name: d.policy.agreed_by_label ?? t("n/a"), date: d.policy.agreed_at ? formatDate(d.policy.agreed_at, "date") : t("Never") })}</p>) : null;

  return (
    <div className="mx-col">
      <Card title={t("Precision floor")} action={d ? <Button variant="secondary" disabled={!can("manage_settings")} title={can("manage_settings") ? undefined : roleReason("manage_settings")} onClick={() => sheet.open("precision-policy", null)}>{floor == null ? t("Agree a floor") : t("Change")}</Button> : undefined}>
        {q.isPending ? <Skeleton lines={2} label={t("Loading rule precision")} /> : policy}
        {d?.mode === "shadow" ? <p role="status"><Badge tone="info">{t("Shadow")}</Badge> {t("Shadow mode: {n} rules would be advisory. Nothing was changed.", { n: shadowN })}</p> : null}
      </Card>
      <Card title={t("Rule precision")} sub={d ? t("{n, plural, one {# rule} other {# rules}}", { n: items.length }) : undefined}
        action={<span className="mx-chips">{STATES.map((s) => <Chip key={s} selected={state === s} onClick={() => setState(state === s ? null : s)} count={items.filter((r) => r.state === s).length}>{stateLabel(s)}</Chip>)}</span>}>
        {q.isPending ? <Skeleton lines={6} label={t("Loading rule precision")} />
          : q.isError || !d ? <ErrorState heading={t("Rule precision could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
          : items.length === 0 ? <EmptyState heading={t("No rule has been judged yet")} body={t("Precision appears when stewards sign records off as not an issue, fix them or accept the risk.")} />
          : shown.length === 0 ? <EmptyState heading={t("No rule in this state")} body={t("Clear the chip to see every rule.")} />
          : <DataTable<RulePrecision> label={t("Rule precision")} rows={shown} rowKey={(r) => r.check_id} height={420} columns={cols} />}
      </Card>
      <Confirm open={ask !== null} title={ask?.kind === "restore" ? t("Restore {rule}?", { rule: ask.rule.check_id }) : t("Dismiss the proposal for {rule}?", { rule: ask?.rule.check_id ?? "" })}
        confirmLabel={ask?.kind === "restore" ? t("Restore") : t("Dismiss")} cancelLabel={t("Cancel")} onCancel={close} onConfirm={go}>
        <Field label={t("Reason")}><Input value={note} onChange={(e) => { setNote(e.target.value); setNeedNote(false); }} /></Field>
        {needNote ? <p role="alert" className="mx-muted">{t("Give a reason.")}</p> : null}
      </Confirm>
    </div>
  );
}
