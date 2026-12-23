"use client";

import { useCrumbs, Flow, RULE_STEPS } from "@/ui/screens/flow";
import { labelText } from "@/lib/v2/labels";
import "./rules.css";
import { useState } from "react";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { applyPromotion, promoteAnyway, putPromotionThresholds, revertPromotion, type PromotionBucket, type PromotionRule, type PromotionThresholds, type PromotionThresholdsRead } from "@/lib/api/v2/rule-promotion";
import { formatModuleName } from "@/lib/format";
import { describeField } from "@/lib/v2/sap-fields";
import type { StatusTone } from "@/lib/v2/status-vocab";
import { Badge, Blank, Button, Card, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, PageHeader, Select, Skeleton, StatTile, useAletheiaScope, useSheet, useToast, type Column } from "@/ui/kit";
import { compactCount, pct, sevLabel } from "./format";
import { useAct, usePromotionModules, usePromotionPreview, usePromotionThresholds } from "./queries";
import { useCan } from "@/ui/screens/admin/common";
import { roleReason } from "@/lib/permissions";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { reviewOf409 } from "@/lib/api/v2/rule-gate";
import { useGateReviews } from "./gateQueries";
import { GateCell } from "./GateChip";
import { TIP_REVIEW_FIRST } from "./gateText";

const BUCKETS: PromotionBucket[] = ["promote", "review", "skip_unused", "needs_value_set"];
const bucketLabel = (b: PromotionBucket) => (b === "promote" ? t("Ready to switch on") : b === "review" ? t("Needs a look") : b === "skip_unused" ? t("Field not used") : t("Needs a value set"));

/** Each verdict in the status vocabulary: ready is go, a look or a missing value set is watch, an unused field is neutral. */
export const BUCKET_TONE: Record<PromotionBucket, StatusTone> = { promote: "go", review: "watch", skip_unused: "neutral", needs_value_set: "watch" };

/** Journey J5 step five: switch on the generated rules that earned it, with the evidence beside each. */
export function Promotion() {
  const crumbs = useCrumbs();
  useInterfaceLang();
  const fx = useFixture();
  const mods = usePromotionModules();
  const list = mods.data?.modules ?? [];
  const [pick, setPick] = useState("");
  // Default to a module this tenant already evaluated, else the biggest pack (not the alphabetical first).
  const fallback = list.find((m) => m.evaluated_at) ?? list.reduce<(typeof list)[number] | undefined>((a, m) => (!a || m.generated > a.generated ? m : a), undefined);
  const mod = pick || fallback?.module || null;
  const prev = usePromotionPreview(mod);
  const [reason, setReason] = useState("");
  const [bucket, setBucket] = useState<PromotionBucket | "all">("all");
  const p = prev.data;
  const gate = useGateReviews();
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const apply = useMutation({
    mutationFn: (m: string) => applyPromotion(m),
    onSuccess: (r) => { void qc.invalidateQueries(); toast(r.needs_review?.length ? t("{a} enabled, {b} need a sample review", { a: r.enabled.length, b: r.needs_review.length }) : t("Rules switched on"), "good"); },
    onError: (e) => toast(errorSentence(e, t("The change did not go through")), "bad"),
  });
  const anyway = useAct(async (a: { m: string; ids: string[] }) => {
    try { return await promoteAnyway(a.m, a.ids, reason); } catch (e) {
      const r = reviewOf409(e);
      if (r) { sheet.open("rule-gate-review", { id: r.id }); throw new Error(TIP_REVIEW_FIRST()); }
      throw e;
    }
  }, () => t("Rules switched on by hand"));
  const revert = useAct((m: string) => revertPromotion(m), () => t("Rules switched back off"));

  useAletheiaScope({
    key: `promotion/${mod ?? "all"}`,
    label: t("Asking about promotion"),
    suggestions: [t("Which rules are ready?")],
    answer: () => ({
      text: p ? p.narrative : t("Pick an object to see which generated rules are ready."),
      evidence: p ? BUCKETS.map((b) => `${bucketLabel(b)}: ${p.counts[b] ?? 0}`) : [],
      actions: [],
    }),
  });

  const rows = (p?.rules ?? []).filter((r) => bucket === "all" || r.bucket === bucket);
  const cols: Column<PromotionRule>[] = [
    { key: "id", label: t("Rule"), render: (r) => <FieldChip code={r.id} description={r.message} /> },
    { key: "field", label: t("Field"), render: (r) => <FieldChip code={r.field} description={r.field_text || describeField(r.field) || ""} /> },
    { key: "severity", label: t("Severity"), render: (r) => sevLabel(r.severity) },
    { key: "bucket", label: t("Verdict"), render: (r) => <Badge tone={BUCKET_TONE[r.bucket]}>{bucketLabel(r.bucket)}</Badge> },
    { key: "failing", label: t("Failing"), align: "end", render: (r) => (r.total ? `${compactCount(r.failing)} / ${compactCount(r.total)}` : <Blank>{t("Not evaluated")}</Blank>) },
    { key: "rate", label: t("Failure rate"), align: "end", render: (r) => (r.total ? pct(r.rate) : <Blank>{t("Not evaluated")}</Blank>) },
    { key: "reason", label: t("Why"), render: (r) => labelText(r.reason) },
    ...(gate.available ? [{ key: "gate", label: t("Sample review"), render: (r: PromotionRule) => <GateCell review={gate.find("promotion", `${p?.module ?? ""}:${r.id}`)} source="promotion" sourceRef={`${p?.module ?? ""}:${r.id}`} /> }] : []),
  ];

  const review = (p?.rules ?? []).filter((r) => r.bucket === "review" && !r.promoted).map((r) => r.id);

  return (
    <>
      <PageHeader crumbs={crumbs("rules",t("Rule promotion"))} stepper={<Flow label={t("Rule change")} at={3} steps={RULE_STEPS()} />}
        title={t("Rule promotion")}
        context={t("Generated rules wait switched off until the evidence says they are safe.")}
        actions={<>
          <Button variant="secondary" href={withFixture("/rules?view=drafts", fx)}>{t("Back to drafts")}</Button>
          <Button variant="secondary" href={withFixture("/admin/scoring", fx)}>{t("Scoring weights and thresholds")}</Button>
        </>}
      />
      {mods.isLoading ? <Skeleton lines={6} label={t("Loading the objects")} /> : mods.isError ? <ErrorState heading={t("Promotion could not be loaded")} retryLabel={t("Try again")} onRetry={() => void mods.refetch()} /> : !list.length ? <EmptyState heading={t("No object has generated rules")} body={t("Run rule generation for an object to see its rules here.")} /> : (
        <div className="mx-col">
          <ThresholdsCard />
          <Card title={t("Objects with generated rules")}>
            <DataTable
              label={t("Objects with generated rules")}
              rowKey={(m) => m.module}
              rows={list}
              height={240}
              selected={mod ?? undefined}
              onSelect={(m) => setPick(m.module)}
              columns={[
                { key: "module", label: t("Object"), render: (m) => <FieldChip code={m.module} description={formatModuleName(m.module)} /> },
                { key: "generated", label: t("Generated"), align: "end", render: (m) => compactCount(m.generated) },
                { key: "promoted", label: t("Switched on"), align: "end", render: (m) => compactCount(m.promoted) },
              ]}
            />
          </Card>
          {prev.isLoading ? <Skeleton lines={6} label={t("Loading the evidence")} /> : p ? (
            <Card title={t("Evidence for {module}", { module: p.module })} sub={p.narrative}>
              <dl className="mx-tiles">
                {BUCKETS.map((b) => <StatTile key={b} label={bucketLabel(b)} value={compactCount(p.counts[b] ?? 0)} note={t("Rules with this verdict")} />)}
                <StatTile label={t("Already on")} value={compactCount(p.promoted)} note={t("Rules already switched on")} />
              </dl>
              <div className="mx-rules-row">
                <Select aria-label={t("Show")} value={bucket} onChange={(e) => setBucket(e.target.value as PromotionBucket | "all")} options={[{ value: "all", label: t("All verdicts") }, ...BUCKETS.map((b) => ({ value: b, label: bucketLabel(b) }))]} />
                <Button variant="primary" disabled={!p.counts.promote || apply.isPending} title={apply.isPending ? t("Wait for the last action to finish.") : !p.counts.promote ? t("No rules are ready to switch on.") : undefined} onClick={() => apply.mutate(p.module)}>{t("Switch on the ready rules")}</Button>
                <Button variant="ghost" disabled={!p.promoted || revert.isPending} title={revert.isPending ? t("Wait for the last action to finish.") : !p.promoted ? t("No rules were switched on here.") : undefined} onClick={() => revert.mutate(p.module)}>{t("Switch them back off")}</Button>
              </div>
              <DataTable label={t("Generated rules")} rowKey={(r) => r.id} rows={rows} columns={cols} height={320} />
              {review.length ? (
                <div className="mx-rules-row">
                  <Field label={t("Reason for switching on by hand")}><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
                  <Button variant="secondary" disabled={!reason.trim() || anyway.isPending} title={anyway.isPending ? t("Wait for the last action to finish.") : !reason.trim() ? t("Enter a reason first.") : undefined} onClick={() => anyway.mutate({ m: p.module, ids: review })}>{t("Switch on {n} rules anyway", { n: review.length })}</Button>
                </div>
              ) : null}
            </Card>
          ) : null}
        </div>
      )}
    </>
  );
}

type ThKey = keyof PromotionThresholds;
const TH_KEYS: ThKey[] = ["min_populated_pct", "max_failure_rate", "min_records", "drift_delta"];
const thLabel = (k: ThKey) => (k === "min_populated_pct" ? t("Least filled, in percent") : k === "max_failure_rate" ? t("Highest failure rate, 0 to 1") : k === "min_records" ? t("Fewest records checked") : t("Largest drift, 0 to 1"));
const thValid = (k: ThKey, v: number) => Number.isFinite(v) && (k === "min_populated_pct" ? v >= 0 && v <= 100 : k === "min_records" ? v >= 1 : v >= 0 && v <= 1);

/** The bars a generated rule must clear before it is ready to switch on, editable by rule managers. */
export function ThresholdsCard() {
  const q = usePromotionThresholds();
  if (q.isLoading) return <Skeleton lines={3} label={t("Loading the thresholds")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("Thresholds could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  return <ThresholdsForm key={TH_KEYS.map((k) => q.data[k]).join("|")} th={q.data} />;
}

function ThresholdsForm({ th }: { th: PromotionThresholdsRead }) {
  const allowed = useCan()("manage_rules");
  const [vals, setVals] = useState<Record<ThKey, string>>(() => Object.fromEntries(TH_KEYS.map((k) => [k, String(th[k])])) as Record<ThKey, string>);
  const save = useAct((v: PromotionThresholds) => putPromotionThresholds(v), () => t("Thresholds saved"));
  const num = (k: ThKey) => Number(vals[k]);
  const bad = TH_KEYS.filter((k) => vals[k].trim() === "" || !thValid(k, num(k)));
  const dirty = TH_KEYS.some((k) => num(k) !== th[k]);
  return (
    <Card title={t("Promotion thresholds")} sub={t("A generated rule is ready to switch on only when it clears every bar.")}>
      <div className="mx-rules-row" data-testid="promotion-thresholds">
        {TH_KEYS.map((k) => (
          <Field key={k} label={thLabel(k)} hint={t("Default {v}", { v: th.defaults[k] })} error={bad.includes(k) ? t("Out of range") : undefined}>
            <Input type="number" inputMode="decimal" value={vals[k]} disabled={!allowed} title={!allowed ? t("Your role cannot do this.") : undefined} onChange={(e) => setVals((o) => ({ ...o, [k]: e.target.value }))} />
          </Field>
        ))}
        <Button variant="primary" disabled={!allowed || !dirty || bad.length > 0 || save.isPending} title={!allowed ? roleReason("manage_rules") : save.isPending ? t("Wait for the last action to finish.") : bad.length > 0 ? t("Fix the values marked in red first.") : !dirty ? t("Nothing has changed yet.") : undefined}
          onClick={() => save.mutate({ min_populated_pct: num("min_populated_pct"), max_failure_rate: num("max_failure_rate"), min_records: num("min_records"), drift_delta: num("drift_delta") })}>{t("Save thresholds")}</Button>
      </div>
    </Card>
  );
}
