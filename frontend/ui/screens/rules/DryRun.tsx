"use client";

import { useCrumbs, Flow, RULE_STEPS } from "@/ui/screens/flow";
import "./rules.css";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { RoleNote, roleReason, useCan } from "@/lib/permissions";
import { runImpactDryRun, type ImpactResult } from "@/lib/api/v2/rule-impact";
import { createCustomRule, createDraft, dryRunCustomRule, dryRunDraftBody, generateDraft, publishDraftById, type CustomRuleDraft } from "@/lib/api/v2/rulelib";
import { labelText, moduleText } from "@/lib/v2/labels";
import { BarList, Button, Card, Field, Input, PageHeader, RuleBuilder, Select, StatTile, Stepper, Textarea, YamlView, useAletheiaScope, useSheet, useToast, type RuleDraft } from "@/ui/kit";
import { reviewOf409 } from "@/lib/api/v2/rule-gate";
import { IntentCheck } from "./IntentCheck";
import { useGate } from "./gateQueries";
import { TIP_REVIEW_FIRST, gatePasses } from "./gateText";
import { compactCount, pct, SEVERITIES, sevLabel } from "./format";
import { useCoverage } from "./queries";
import { DdicPicker } from "./DdicPicker";

const NO_CHANGE = "keep";
const CONDITIONS = ["null_check", "domain_value_check", "regex_check"] as const;
const condLabel = (c: string) => (c === "null_check" ? t("is empty") : c === "domain_value_check" ? t("is not one of the values") : t("does not match the pattern"));

/** The builder's field, condition and value as the body /rules/custom and /rules/dry-run take. */
export function customBody(module: string, d: RuleDraft): CustomRuleDraft {
  const check_class = d.condition as CustomRuleDraft["check_class"];
  return {
    module, check_class, field: d.field, severity: d.severity,
    message: `${d.field} ${condLabel(d.condition)}${d.value ? ` ${d.value}` : ""}`,
    ...(check_class === "domain_value_check" ? { allowed_values: d.value.split(",").map((v) => v.trim()).filter(Boolean) } : {}),
    ...(check_class === "regex_check" ? { pattern: d.value } : {}),
  };
}

/** Journey J5 steps three and four: write a rule, see what it would do, then save and publish it. */
export function DryRun() {
  const crumbs = useCrumbs();
  useInterfaceLang();
  const may = useCan()("manage_rules");
  const fx = useFixture();
  const toast = useToast();
  const qc = useQueryClient();
  const sp = useSearchParams();
  const [module, setModule] = useState(sp.get("module") ?? "material_master");
  const [ruleId, setRuleId] = useState(sp.get("rule") ?? "");
  const [severity, setSeverity] = useState(NO_CHANGE);
  const [description, setDescription] = useState("");
  const [yaml, setYaml] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const fail = (e: unknown) => toast(e instanceof Error ? e.message : t("The change did not go through"), "bad");

  const impact = useMutation({
    mutationFn: () => runImpactDryRun({ module, rule_id: ruleId.trim(), ...(severity !== NO_CHANGE ? { rule: { severity } } : {}) }),
    onError: fail,
  });
  const gen = useMutation({
    mutationFn: () => generateDraft({ module, description }),
    onSuccess: (g) => { setYaml(g.rule_yaml); if (!g.valid) toast(g.errors.join(", ") || t("The draft has errors"), "bad"); },
    onError: fail,
  });
  const dry = useMutation({ mutationFn: () => dryRunDraftBody({ module, rule_yaml: yaml }), onError: fail });
  const save = useMutation({
    mutationFn: () => createDraft({ module, rule_yaml: yaml }),
    onSuccess: (d) => { setSaved(d.id); void qc.invalidateQueries(); toast(t("Draft saved"), "good"); },
    onError: fail,
  });
  const gate = useGate();
  const sheet = useSheet();
  const [meaningOk, setMeaningOk] = useState(false);
  const review = saved ? gate.find("authored", saved) : null;
  const publish = useMutation({
    mutationFn: () => publishDraftById(saved ?? ""),
    onSuccess: () => { void qc.invalidateQueries(); toast(t("Draft published"), "good"); },
    onError: (e) => {
      const r = reviewOf409(e);
      if (r) { sheet.open("rule-gate-review", { id: r.id }); toast(TIP_REVIEW_FIRST(), "bad"); } else fail(e);
    },
  });
  const flow = !yaml.trim() ? 0 : !saved ? 1 : !(meaningOk || review) ? 2 : !gatePasses(review) ? 3 : 4;

  const [draft, setDraft] = useState<RuleDraft>({ field: "", condition: "", value: "", severity: "medium" });
  const cov = useCoverage([module.trim()])[0]?.data;
  const fields = [...new Set((cov?.views ?? []).flatMap((v) => v.rules.map((x) => x.field).filter((f): f is string => Boolean(f))))].sort()
    .map((f) => ({ value: f, label: `${f}, ${labelText(f)}` }));
  const [picked, setPicked] = useState<{ value: string; label: string }[]>([]);
  const allFields = [...fields, ...picked.filter((p) => !fields.some((f) => f.value === p.value))];
  const pick = (field: string, text: string) => { setPicked((p) => [...p.filter((x) => x.value !== field), { value: field, label: `${field}, ${text}` }]); setDraft((d) => ({ ...d, field })); };
  const custom = useMutation({ mutationFn: () => dryRunCustomRule(customBody(module.trim(), draft)), onError: fail });
  const customSave = useMutation({
    mutationFn: () => createCustomRule(customBody(module.trim(), draft)),
    onSuccess: (x) => { void qc.invalidateQueries(); toast(t("Rule {id} saved", { id: x.id }), "good"); },
    onError: fail,
  });
  const c = custom.data;

  const r: ImpactResult | undefined = impact.data;
  const d = dry.data;

  useAletheiaScope({
    key: "rules/dry-run",
    label: t("Asking about a rule change"),
    suggestions: [t("What would this change break?")],
    answer: () => ({
      text: r && r.evaluated ? t("{n} records would fail, a failure rate of {p}.", { n: compactCount(r.records_failing ?? 0), p: pct(r.failure_rate) }) : t("Run the impact check first, then ask again."),
      evidence: r?.delta ? [t("{n} newly failing", { n: compactCount(r.delta.newly_failing) }), t("{n} newly passing", { n: compactCount(r.delta.newly_passing) })] : [],
      actions: [],
    }),
  });

  return (
    <>
      <PageHeader crumbs={crumbs("rules",t("Try a rule change"))} stepper={<Flow label={t("Rule change")} at={2} steps={RULE_STEPS()} />}
        title={t("Try a rule change")}
        context={r?.evaluated ? t("{n} records would fail the changed rule, a failure rate of {p}.", { n: compactCount(r.records_failing ?? 0), p: pct(r.failure_rate) }) : c && !c.error ? t("Your rule would fail {n} of {m} records.", { n: compactCount(c.failing), m: compactCount(c.population) }) : t("See what a rule would do to your records before it goes live.")}
        actions={<>
          <Button variant="secondary" href={withFixture("/rules?view=drafts", fx)}>{t("Back to drafts")}</Button>
          <Button variant="secondary" href={withFixture("/rules/promotion", fx)}>{t("Go to promotion")}</Button>
        </>}
      />
      <div className="mx-split">
        <div className="mx-col">
          <Card title={t("Impact of a change")} sub={t("Runs the rule over the latest data and compares it with now.")}>
            <div className="mx-rules-form">
              <Field label={t("Object")} hint={moduleText(module)}><Input value={module} onChange={(e) => setModule(e.target.value)} /></Field>
              <Field label={t("Rule to change")} hint={t("The rule id, such as MM142. To test a new rule, draft it beside this and try it on the data.")}><Input value={ruleId} onChange={(e) => setRuleId(e.target.value)} /></Field>
              <Field label={t("Severity")}>
                <Select value={severity} onChange={(e) => setSeverity(e.target.value)} options={[{ value: NO_CHANGE, label: t("Keep as is") }, ...SEVERITIES.map((s) => ({ value: s, label: sevLabel(s) }))]} />
              </Field>
              <div className="mx-rules-row"><RoleNote may={may} action="manage_rules" /><Button variant="primary" disabled={!may || !module.trim() || !ruleId.trim() || impact.isPending} title={!may ? roleReason("manage_rules") : impact.isPending ? t("Wait for the last action to finish.") : !module.trim() || !ruleId.trim() ? t("Enter a module and a rule first.") : undefined} onClick={() => impact.mutate()}>{t("Check the impact")}</Button></div>
            </div>
            {r ? (
              r.evaluated ? (
                <div className="mx-col">
                  <dl className="mx-tiles">
                    <StatTile label={t("Records failing")} value={compactCount(r.records_failing ?? 0)} note={t("of {n} checked", { n: compactCount(r.records_evaluated ?? 0) })} />
                    <StatTile label={t("Failure rate")} value={pct(r.failure_rate)} note={t("Share of checked records that fail")} />
                    {r.dqs && r.dqs.before != null && r.dqs.after != null ? <StatTile label={t("Quality score")} value={`${Math.round(r.dqs.before)} / ${Math.round(r.dqs.after)}`} note={t("before and after")} /> : null}
                    {r.delta ? <StatTile label={t("Newly failing")} value={compactCount(r.delta.newly_failing)} note={t("{n} newly passing", { n: compactCount(r.delta.newly_passing) })} /> : null}
                  </dl>
                  {r.failing_shapes?.length ? <BarList label={t("What the failures look like")} items={r.failing_shapes.map((s) => ({ id: s.shape, label: s.shape, value: s.count }))} /> : null}
                  <p className="mx-muted">{r.row_cap.note}</p>
                </div>
              ) : <p className="mx-muted">{r.reason ?? t("The rule could not be evaluated.")}</p>
            ) : null}
          </Card>
        </div>
        <div className="mx-col">
          <Card title={t("Build a rule from fields")} sub={t("Pick a field of {object}, a condition and a severity, then try it on the data.", { object: moduleText(module) })}>
            <DdicPicker suggestion={draft.field || (module.startsWith("material") ? "MARA.MTART" : "KNA1.KTOKD")} onPick={pick} />
            <RuleBuilder draft={draft} onChange={setDraft} fields={allFields} conditions={CONDITIONS.map((v) => ({ value: v, label: condLabel(v) }))}
              severities={SEVERITIES.map((v) => ({ value: v, label: sevLabel(v) }))}
              labels={{ field: t("Field"), condition: t("Condition"), value: t("Value or pattern"), severity: t("Severity"), dryRun: t("Try it on the data"), save: t("Save rule"), result: t("Result of the check") }}
              busy={!may || custom.isPending || customSave.isPending} onDryRun={() => may && custom.mutate()} onSave={() => may && customSave.mutate()}
              result={c ? (c.error ? <p className="mx-muted">{c.error}</p> : (
                <dl className="mx-tiles">
                  <StatTile label={t("Records failing")} value={compactCount(c.failing)} note={t("of {n} checked", { n: compactCount(c.population) })} />
                  <StatTile label={t("Pass rate")} value={pct(c.pass_rate)} note={c.grain ? t("One row per {grain}", { grain: c.grain }) : t("Share of checked records that pass")} />
                </dl>
              )) : <p className="mx-muted">{t("Nothing tried yet. Example: field is empty, severity high, then Try it on the data. You see how many records would fail.")}</p>} />
          </Card>
          <Card title={t("Write a new rule")} sub={t("Describe it in words, then check and save the draft.")}>
            {gate.available ? <Stepper label={t("Rule steps")} current={flow} steps={[{ id: "describe", label: t("Describe") }, { id: "rule", label: t("Rule") }, { id: "meaning", label: t("Check the meaning") }, { id: "review", label: t("Sample review") }, { id: "publish", label: t("Publish") }]} /> : null}
            <div className="mx-rules-form">
              <Field label={t("What should the rule check?")}><Input value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
              <div className="mx-rules-row"><RoleNote may={may} action="manage_rules" />
              <Button variant="secondary" disabled={!may || !description.trim() || gen.isPending} title={!may ? roleReason("manage_rules") : gen.isPending ? t("Wait for the last action to finish.") : !description.trim() ? t("Describe the rule first.") : undefined} onClick={() => gen.mutate()}>{t("Draft the rule")}</Button></div>
              <Field label={t("Rule definition")}>
                <Textarea mono value={yaml} onChange={(e) => setYaml(e.target.value)} rows={8} spellCheck={false} aria-label={t("Rule definition")} />
              </Field>
              <div className="mx-rules-row">
                <Button variant="secondary" disabled={!may || !yaml.trim() || dry.isPending} title={!may ? roleReason("manage_rules") : dry.isPending ? t("Wait for the last action to finish.") : !yaml.trim() ? t("Draft or paste a rule first.") : undefined} onClick={() => dry.mutate()}>{t("Try it on the data")}</Button>
                <Button variant="secondary" disabled={!may || !yaml.trim() || save.isPending} title={!may ? roleReason("manage_rules") : save.isPending ? t("Wait for the last action to finish.") : !yaml.trim() ? t("Draft or paste a rule first.") : undefined} onClick={() => save.mutate()}>{t("Save as draft")}</Button>
                <Button variant="primary" disabled={!may || !saved || publish.isPending || gate.blocks(review)} title={!may ? roleReason("manage_rules") : publish.isPending ? t("Wait for the last action to finish.") : !saved ? t("Save the draft first.") : gate.blocks(review) ? TIP_REVIEW_FIRST() : undefined} onClick={() => publish.mutate()}>{t("Publish")}</Button>
              </div>
            </div>
            {yaml ? <YamlView label={t("Rule definition")} text={yaml} /> : null}
            {saved && gate.available ? <IntentCheck draftId={saved} description={description} onApproved={() => setMeaningOk(true)} onEditDescription={() => document.querySelector<HTMLInputElement>("input")?.focus()} onEditRule={() => document.querySelector("textarea")?.focus()} /> : null}
            {d ? (
              d.evaluated ? (
                <dl className="mx-tiles">
                  <StatTile label={t("Records failing")} value={compactCount(d.hits)} note={t("of {n} checked", { n: compactCount(d.population) })} />
                  <StatTile label={t("Pass rate")} value={pct(d.pass_rate)} note={t("of {n} checked", { n: compactCount(d.population) })} />
                </dl>
              ) : <p className="mx-muted">{d.reason}</p>
            ) : null}
          </Card>
        </div>
      </div>
    </>
  );
}
