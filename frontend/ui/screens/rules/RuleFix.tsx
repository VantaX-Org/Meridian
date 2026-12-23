"use client";

import "./rules.css";
import { useState } from "react";
import { t } from "@/lib/v2/i18n";
import { Button, Field, Input, Select, StatTile, Textarea, Toggle, EmptyState, DiffView } from "@/ui/kit";
import { useCan } from "@/ui/screens/admin/common";
import { roleReason } from "@/lib/permissions";
import { RULE_VERSION_TRANSITIONS } from "@/lib/api/rule-authoring";
import { createRuleVersion, endSuppression, setRuleEnabled, transitionRuleVersion, type RuleVersionState } from "@/lib/api/v2/rulelib";
import { draftTunedVersion } from "@/lib/api/v2/pilot";
import { handOffRule, suppressRule, type RuleScope } from "@/lib/api/v2/object";
import { useStewards } from "@/lib/v2/object-queries";
import { pct } from "./format";
import { FailedReads } from "./FailedReads";
import { useAct, useFeedback, useSuppressions, useTuning, useVersionDiff } from "./queries";
import { formatDate } from "@/lib/format";

const inDays = (n: number) => new Date(Date.now() + n * 86_400_000).toISOString().slice(0, 10);

/** Everything that changes a rule: switch it, suppress it, tune it, hand it off, move its versions. */
export function RuleFix({ id, scope }: { id: string; scope: RuleScope }) {
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState(inDays(30));
  const [assignee, setAssignee] = useState("");
  const [note, setNote] = useState("");
  const [due, setDue] = useState(inDays(14));
  const [diffAt, setDiffAt] = useState<number | null>(null);
  const feedbackQ = useFeedback(id);
  const feedback = feedbackQ.data?.rules.find((r) => r.check_id === id);
  const supQ = useSuppressions();
  const sup = (supQ.data?.suppressions ?? []).filter((s) => s.check_id === id && s.active);
  const tuneQ = useTuning();
  const tune = (tuneQ.data?.proposals ?? []).filter((p) => p.rule_id === id);
  const stewardsQ = useStewards(true);
  const stewards = stewardsQ.data ?? [];
  const rid = scope.tenant_rule?.id ?? id; // versions live on the tenant row
  const diffQ = useVersionDiff(rid, diffAt);
  const diff = diffQ.data;

  const toggle = useAct((on: boolean) => setRuleEnabled(rid, on), () => t("Rule switch saved"));
  const suppress = useAct(() => suppressRule(id, reason, new Date(until).toISOString()), () => t("Rule suppressed"));
  const unsuppress = useAct((sid: string) => endSuppression(sid), () => t("Suppression ended"));
  const tuned = useAct((rid: string) => draftTunedVersion(rid), () => t("Tuned version drafted"));
  const hand = useAct(() => handOffRule({ check_id: id, module: scope.module ?? "", assignee_id: assignee, note, due_date: due }), () => t("Rule handed off"));
  const canWrite = useCan()("manage_rules");
  const [vbody, setVbody] = useState("");
  const [vnote, setVnote] = useState("");
  const vparsed = (() => { try { const o: unknown = JSON.parse(vbody); return o && typeof o === "object" && !Array.isArray(o) ? (o as Record<string, unknown>) : null; } catch { return null; } })();
  const propose = useAct(async () => { const r = (await createRuleVersion(rid, vparsed ?? {}, vnote)) as { version?: number }; if (r.version) setDiffAt(r.version); setVbody(""); setVnote(""); }, () => t("Version drafted"));
  const [changed, setChanged] = useState<{ version: number; to: RuleVersionState; n: number } | null>(null);
  const move = useAct(async (a: { version: number; to: RuleVersionState }) => {
    setChanged(null);
    try { return await transitionRuleVersion(rid, a.version, a.to); } catch (e) {
      const d = (e as { response?: { data?: { detail?: unknown; tests?: unknown } } })?.response?.data;
      if (d?.detail === "rule_tests_changed") {
        const n = Array.isArray(d.tests) ? d.tests.length : 0;
        setChanged({ ...a, n });
        throw new Error(t("{n} saved tests give a different answer with this version. Re-answer them, then run again.", { n }));
      }
      throw e;
    }
  }, () => t("Version moved"));

  return (
    <div className="mx-rules-form">
      <FailedReads qs={[feedbackQ, supQ, tuneQ, stewardsQ, diffQ]} />
      {scope.tenant_rule ? <Toggle label={t("Rule is on")} checked={scope.tenant_rule.enabled} disabled={toggle.isPending} title={toggle.isPending ? t("Wait for the last action to finish.") : undefined} onChange={(v) => toggle.mutate(v)} /> : <p className="mx-muted">{t("This rule is not in your library yet.")}</p>}

      <h3 className="mx-card-t">{t("Suppress")}</h3>
      <div className="mx-rules-row">
        <Field label={t("Reason")}><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <Field label={t("Until")}><Input type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></Field>
        <Button variant="secondary" disabled={!reason.trim() || suppress.isPending} title={suppress.isPending ? t("Wait for the last action to finish.") : !reason.trim() ? t("Enter a reason first.") : undefined} onClick={() => suppress.mutate(undefined)}>{t("Suppress the rule")}</Button>
      </div>
      {sup.length ? (
        <ul className="mx-rules-list" aria-label={t("Active suppressions")}>
          {sup.map((s) => (
            <li key={s.id} className="mx-rules-item">
              <span>{s.reason}</span>
              <span className="mx-muted">{t("Until {date}", { date: formatDate(s.expires_at, "date") })}</span>
              <Button variant="ghost" disabled={unsuppress.isPending} title={unsuppress.isPending ? t("Wait for the last action to finish.") : undefined} onClick={() => unsuppress.mutate(s.id)}>{t("End suppression")}</Button>
            </li>
          ))}
        </ul>
      ) : null}

      <h3 className="mx-card-t">{t("Feedback")}</h3>
      {feedback ? (
        <dl className="mx-tiles">
          <StatTile label={t("Flagged by people")} value={feedback.flagged} note={t("Failures people have reviewed")} />
          <StatTile label={t("Called false positive")} value={feedback.false_positive} note={t("of {n} flagged", { n: String(feedback.flagged) })} />
          <StatTile label={t("Confirmed real")} value={feedback.real} note={t("of {n} flagged", { n: String(feedback.flagged) })} />
          <StatTile label={t("False positive rate")} value={pct(feedback.false_positive_rate)} note={t("Flags that were false positives")} />
        </dl>
      ) : <p className="mx-muted">{t("Nobody has given feedback on this rule yet.")}</p>}

      <h3 className="mx-card-t">{t("Tuning")}</h3>
      {tune.length ? tune.map((p) => (
        <div key={p.rule_id} className="mx-rules-item">
          <p>{p.rationale}</p>
          <p className="mx-muted">{t("Precision {a} to {b}, {n} false positives removed, {m} real lost", { a: pct(p.precision_before), b: pct(p.precision_after), n: p.fp_removed, m: p.real_lost })}</p>
          {p.pending ? <p className="mx-muted">{t("Version {n} is waiting as {state}", { n: p.pending.version, state: p.pending.state })}</p> : <Button variant="secondary" disabled={tuned.isPending} title={tuned.isPending ? t("Wait for the last action to finish.") : undefined} onClick={() => tuned.mutate(p.rule_id)}>{t("Draft the tuned version")}</Button>}
        </div>
      )) : <EmptyState heading={t("No tuning is proposed for this rule.")} body={t("A proposal appears here when the rule can be tuned.")} />}

      <h3 className="mx-card-t">{t("Hand off to a steward")}</h3>
      <div className="mx-rules-row">
        <Field label={t("Steward")}><Select value={assignee} onChange={(e) => setAssignee(e.target.value)} options={[{ value: "", label: t("Choose a steward") }, ...stewards.map((s) => ({ value: s.id, label: s.name ?? s.email }))]} /></Field>
        <Field label={t("Note")}><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        <Field label={t("Due")}><Input type="date" value={due} onChange={(e) => setDue(e.target.value)} /></Field>
        <Button variant="secondary" disabled={!assignee || hand.isPending} title={hand.isPending ? t("Wait for the last action to finish.") : !assignee ? t("Choose who to hand off to first.") : undefined} onClick={() => hand.mutate(undefined)}>{t("Hand off")}</Button>
      </div>

      <h3 className="mx-card-t">{t("Versions")}</h3>
      {scope.versions.length ? (
        <ul className="mx-rules-list" aria-label={t("Versions")}>
          {scope.versions.map((v) => (
            <li key={v.version} className="mx-rules-item">
              <span>{t("Version {n}, {state}", { n: v.version, state: v.state })}</span>
              <span className="mx-muted">{[v.author, v.note].filter(Boolean).join(", ")}</span>
              <div className="mx-rules-row">
                <Button variant="ghost" onClick={() => setDiffAt(v.version)}>{t("Show changes")}</Button>
                {(RULE_VERSION_TRANSITIONS[v.state as RuleVersionState] ?? []).map((to) => (
                  <Button key={to} variant="secondary" disabled={move.isPending} title={move.isPending ? t("Wait for the last action to finish.") : undefined} onClick={() => move.mutate({ version: v.version, to })}>{t("Move to {state}", { state: to })}</Button>
                ))}
              </div>
            </li>
          ))}
        </ul>
      ) : <EmptyState heading={t("No versions yet")} body={t("A version appears here after the rule is changed.")} />}
      {changed ? (
        <p role="alert" className="mx-muted">
          {t("{n} saved tests give a different answer with this version. Re-answer them, then run again.", { n: changed.n })}{" "}
          <Button variant="secondary" disabled={move.isPending} onClick={() => move.mutate({ version: changed.version, to: changed.to })}>{t("Run the tests again")}</Button>
        </p>
      ) : null}
      <h3 className="mx-card-t">{t("Propose a new version")}</h3>
      <div className="mx-rules-form">
        <Field label={t("Rule definition as JSON")}><Textarea rows={6} value={vbody} onChange={(e) => setVbody(e.target.value)} /></Field>
        <Field label={t("Note")}><Input value={vnote} onChange={(e) => setVnote(e.target.value)} /></Field>
        <Button variant="secondary" disabled={!canWrite || !vparsed || propose.isPending} title={!canWrite ? roleReason("manage_rules") : propose.isPending ? t("Wait for the last action to finish.") : !vparsed ? t("The definition must be a JSON object.") : undefined} onClick={() => propose.mutate(undefined)}>{t("Draft the version")}</Button>
        {!canWrite ? <p className="mx-muted">{t("You need the manage rules permission to draft a version.")}</p> : vbody && !vparsed ? <p className="mx-muted">{t("The definition must be a JSON object.")}</p> : <p className="mx-muted">{t("A new version starts as a draft and shows its changes below. It applies only after review.")}</p>}
      </div>
      {diff ? <DiffView label={t("Changes between versions")} diff={diff.diff} /> : null}
    </div>
  );
}
