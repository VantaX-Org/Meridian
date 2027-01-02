"use client";

import "./rules.css";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { formatModuleName } from "@/lib/format";
import { useRuleScope } from "@/lib/v2/object-queries";
import { setRuleEnabled } from "@/lib/api/v2/rulelib";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getPrecisionPolicy, putPrecisionPolicy, type PolicyBody } from "@/lib/api/v2/rule-precision";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { Button, ErrorState, Field, FieldChip, Input, SeverityPill, Skeleton, StatTile, Toggle, useSheet, useToast } from "@/ui/kit";
import type { Severity } from "@/ui/kit/SeverityStrip";
import { checkId, compactCount, pct, ruleCheck, sevLabel, type RuleArg } from "./format";
import { useAct, useRuleLibrary } from "./queries";
import { RuleSourceLine } from "./RuleSourceLine";

/** The library row's quick view: what the rule is, whether it is on, and the way into its page. */
export function LibraryRuleSheet({ arg }: { arg: RuleArg }) {
  const fx = useFixture();
  const lib = useRuleLibrary();
  const r = lib.data?.rules.find((x) => x.id === arg.id || ruleCheck(x) === arg.id);
  const toggle = useAct((on: boolean) => setRuleEnabled(arg.id, on), () => t("Rule switch saved"));
  if (lib.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void lib.refetch()} />;
  if (!r) return <Skeleton lines={4} label={t("Loading the rule")} />;
  return (
    <div className="mx-rules-form">
      <FieldChip code={ruleCheck(r)} description={r.name.slice(ruleCheck(r).length).replace(/^\s*:\s*/, "")} />
      <p>{r.description}</p>
      <p><SeverityPill sev={r.severity as Severity} label={sevLabel(r.severity)} /> <span className="mx-muted">{formatModuleName(r.module)}</span></p>
      <dl className="mx-tiles">
        <StatTile label={t("Pass rate")} value={pct(r.last_pass_rate)} note={t("Records passing at the last run")} />
        <StatTile label={t("Records failing")} value={r.last_affected_count == null ? t("n/a") : compactCount(r.last_affected_count)} note={t("Records that failed at the last run")} />
      </dl>
      <Toggle label={t("Rule is on")} checked={r.enabled} disabled={toggle.isPending} title={toggle.isPending ? t("Wait for the last action to finish.") : undefined} onChange={(v) => toggle.mutate(v)} />
      <Button variant="primary" href={withFixture(`/r/${encodeURIComponent(ruleCheck(r))}`, fx)}>{t("Open the rule")}</Button>
    </div>
  );
}

/** A rule named by its check id from anywhere in the app: its meaning, failing count and the way into its page. */
export function RuleSheet({ arg }: { arg: RuleArg }) {
  const fx = useFixture();
  const id = checkId(arg.id);
  const q = useRuleScope(id);
  const s = q.data;
  if (q.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!s) return <Skeleton lines={4} label={t("Loading the rule")} />;
  return (
    <div className="mx-rules-form">
      <FieldChip code={id} description={s.definition.message ?? undefined} />
      {s.authority.why_it_matters ? <p>{s.authority.why_it_matters}</p> : null}
      <RuleSourceLine source={s.authority.source} />
      <dl className="mx-tiles">
        <StatTile label={t("Records failing")} value={compactCount(s.failing_records)} note={t("Records that fail this rule")} />
      </dl>
      <Button variant="primary" href={withFixture(`/r/${encodeURIComponent(id)}`, fx)}>{t("Open the rule")}</Button>
      <Button variant="ghost" href={withFixture(`/r/${encodeURIComponent(id)}?tab=fix`, fx)}>{t("Open the fix tab")}</Button>
    </div>
  );
}

/** Agree the precision floor. Opens with the suggested values filled in; nothing is applied until Save. */
export function PolicySheet() {
  const sheet = useSheet();
  const toast = useToast();
  const qc = useQueryClient();
  const can = useCan();
  const cur = useQuery({ queryKey: ["v2", "precision-policy", useFixture()], queryFn: getPrecisionPolicy });
  const p = cur.data;
  const [v, setV] = useState<Record<string, string> | null>(null);
  const save = useMutation({
    mutationFn: (b: PolicyBody) => putPrecisionPolicy(b),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The precision floor is agreed."), "good"); sheet.close(); },
    onError: (e) => toast(errorSentence(e, t("The change was not saved.")), "bad"),
  });
  if (cur.isPending) return <Skeleton lines={5} label={t("Loading the policy")} />;
  if (cur.isError || !p) return <ErrorState heading={t("The policy could not be loaded")} retryLabel={t("Try again")} onRetry={() => void cur.refetch()} />;
  const form = v ?? { floor: String(Math.round((p.floor ?? p.suggested_floor) * 100)), min: String(p.min_decisions), conf: String(Math.round(p.confidence * 100)), actors: String(p.min_actors), cap: String(p.bulk_cap) };
  const set = (k: string, x: string) => setV({ ...form, [k]: x });
  const n = (k: string) => Number(form[k]);
  const bad = {
    floor: !(n("floor") >= 50 && n("floor") <= p.target * 100),
    min: !(Number.isInteger(n("min")) && n("min") >= 10 && n("min") <= 1000),
    conf: !(n("conf") >= 80 && n("conf") <= 99),
    actors: !(Number.isInteger(n("actors")) && n("actors") >= 1 && n("actors") <= 5),
    cap: !(Number.isInteger(n("cap")) && n("cap") >= 1 && n("cap") <= 1000),
  };
  const err = (k: keyof typeof bad, text: string) => (bad[k] ? text : undefined);
  return (
    <div className="mx-rules-form">
      <h2 className="mx-card-t">{t("Precision floor")}</h2>
      <p>{t("A rule whose findings stay below this floor, with enough decisions behind it, is proposed as advisory. The floor suggested here is a starting point. It applies only when you save.")}</p>
      <Field label={t("Precision floor (%)")} error={err("floor", t("Between 50 and {max}.", { max: Math.round(p.target * 100) }))}><Input type="number" value={form.floor} onChange={(e) => set("floor", e.target.value)} /></Field>
      <Field label={t("Decisions needed before a rule is rated")} error={err("min", t("Between 10 and 1000."))}><Input type="number" value={form.min} onChange={(e) => set("min", e.target.value)} /></Field>
      <Field label={t("Confidence (%)")} error={err("conf", t("Between 80 and 99."))}><Input type="number" value={form.conf} onChange={(e) => set("conf", e.target.value)} /></Field>
      <Field label={t("People who must have decided")} error={err("actors", t("Between 1 and 5."))}><Input type="number" value={form.actors} onChange={(e) => set("actors", e.target.value)} /></Field>
      <Field label={t("Most records one person can sign off in one go")} error={err("cap", t("Between 1 and 1000."))}><Input type="number" value={form.cap} onChange={(e) => set("cap", e.target.value)} /></Field>
      <Button variant="primary" disabled={!can("manage_settings") || Object.values(bad).some(Boolean) || save.isPending} title={can("manage_settings") ? undefined : roleReason("manage_settings")} onClick={() => save.mutate({ floor: n("floor") / 100, min_decisions: n("min"), confidence: n("conf") / 100, min_actors: n("actors"), bulk_cap: n("cap") })}>{t("Agree the floor")}</Button>
    </div>
  );
}
