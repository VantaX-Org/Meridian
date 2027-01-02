"use client";

/** The finding card's intelligence (GET /findings/intel, api/services/finding_intel.py) in words: root cause, impact,
 * predicted load failure and the fix draft. A part the server could not fill reads as unknown, with the reason. */
import { useQuery } from "@tanstack/react-query";
import { getFindingIntel, type FindingIntel, type IntelFix, type IntelImpact, type IntelPrediction, type IntelRootCause } from "@/lib/api/v2/findings";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatModuleName } from "@/lib/format";
import { whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useMoveText } from "@/lib/v2/i18n/move";
import { FindingCard, type FindingCardProps, type FindingIntelView } from "@/ui/kit";

type Row = NonNullable<FindingIntelView["rows"]>[number];
type MoveText = ReturnType<typeof useMoveText>;

const pct = (n: number | null | undefined) => (n === null || n === undefined ? "" : String(Math.round(n * 10) / 10));

const UNKNOWN_CAUSE: Record<string, () => string> = {
  not_computed: () => t("Unknown: the change documents have not been read for this run yet."),
  no_change_documents: () => t("Unknown: the change documents could not be read."),
  no_origin: () => t("Unknown: no change document names who set the values."),
};

const NO_FIX: Record<string, () => string> = {
  blank_needs_person: () => t("No machine fix: a blank value must come from a person."),
  duplicate_needs_merge: () => t("No machine fix: duplicates are resolved in match and merge."),
  stale_needs_owner: () => t("No machine fix: the record's owner must review it."),
  relation_needs_person: () => t("No machine fix: which of the related fields is wrong needs a person."),
  reference_needs_person: () => t("No machine fix: the reference must be chosen by a person."),
  no_value_list: () => t("No machine fix: the rule has no value list to take a value from."),
  multi_value: () => t("No machine fix: the field holds several codes at once."),
  no_pattern: () => t("No machine fix: the rule has no pattern to reshape to."),
  custom_rule: () => t("No derivation: this is a rule of your own."),
  judgement_needed: () => t("No machine fix: this needs a person's judgement."),
  nothing_verified: () => t("No fix passed the rule on the failing records."),
  nothing_failing: () => t("Nothing fails this rule at the latest run."),
  has_fix: () => t("The rule carries its own fix."),
  not_evaluated: () => t("The rule could not run on the latest extraction."),
};

/** Why a rule has no fix draft, in words, by the server's reason code. */
export const noFixText = (reason: string | null | undefined): string => (NO_FIX[reason ?? ""] ?? NO_FIX.judgement_needed)();

const KINDS: Record<string, () => string> = {
  explicit: () => t("The rule's own fix"),
  snap_value_list: () => t("Snap to the rule's value list"),
  snap_domain: () => t("Snap to the domain's fixed values"),
  snap_check_table: () => t("Snap to the check table"),
  snap_target_keys: () => t("Snap to the target's keys"),
  date_dats: () => t("Rewrite the date as YYYYMMDD"),
  conform_pattern: () => t("Reshape to the rule's pattern"),
  copy_equal: () => t("Copy the field it must equal"),
  instruction: () => t("Instruction from the move check"),
};
/** The table or list a fix takes its values from; none for a fix on the record itself or a move check's instruction
 * (its citation is the card's Source). */
export const valuesFrom = (b: { kind: string; target?: string | null } | null | undefined): string | null =>
  b?.target && b.kind !== "registry" && b.target !== "rule" && b.target !== "record" ? b.target : null;

/** How a fix was found, in words, by fix_derive kind. */
export const fixKindText = (kind: string | null | undefined): string => (kind ? KINDS[kind]?.() ?? kind : "");

function cause(rc: IntelRootCause, mt: MoveText): Row {
  const label = t("Root cause");
  const edits = rc.source_edits ? ` ${t("{n, plural, one {# record was} other {# records were}} changed in SAP after a decision on it.", { n: rc.source_edits })}` : "";
  const d = rc.detail as Record<string, string | number | undefined>;
  if (rc.kind === "config") return { label, value: t("Configuration: the failing values are not set up in the system ({element}).", { element: String(d.element ?? "") }) + edits };
  if (rc.kind === "data") return { label, value: t("Data: the values are set up in configuration; the records use them wrongly ({element}).", { element: String(d.element ?? "") }) + edits };
  if (rc.kind === "data_and_config") return { label, value: t("Both: {a} failing values are in configuration, {b} are not.", { a: whole(Number(d.in_config ?? 0)), b: whole(Number(d.not_in_config ?? 0)) }) + edits };
  if (rc.kind === "structural") return { label, value: mt(String(d.message_id ?? "") + ".message", String(d.message ?? "")) };
  if (rc.kind === "origin" && rc.origin) {
    const o = rc.origin;
    const vars = { share: pct(o.share), tcode: o.tcode || t("no transaction") };
    const text = o.origin === "migration" ? t("{share}% were created by a migration load before go-live via {tcode} and never changed.", vars)
      : o.origin === "interface" ? t("{share}% were last set by an interface or batch user via {tcode}.", vars)
      : o.origin === "dialog" ? t("{share}% were last set in dialog via {tcode}.", vars)
      : t("{share}% have no change document.", vars);
    const band = o.share_low !== null && o.share_low !== undefined ? ` ${t("95% interval {low} to {high}%, from {n} of {of} records.", { low: pct(o.share_low), high: pct(o.share_high), n: whole(o.analysed), of: whole(o.total) })}` : "";
    return { label, value: text + band + edits };
  }
  return { label, value: (UNKNOWN_CAUSE[rc.unknown_reason ?? ""] ?? UNKNOWN_CAUSE.not_computed)() + edits, unknown: true };
}

function impact(im: IntelImpact): Row {
  const label = t("Impact");
  const parts: string[] = [];
  for (const f of im.features) {
    const tx = f.transactions.length ? ` (${f.transactions.join(", ")})` : "";
    parts.push((f.impact === "full_block" ? t("Blocks {feature}", { feature: f.feature ?? "" }) : f.impact === "degraded" ? t("Degrades {feature}", { feature: f.feature ?? "" }) : t("Touches {feature}", { feature: f.feature ?? "" })) + tx);
  }
  const s = im.score;
  if (s && s.before !== null && s.before !== undefined && s.after !== null && s.after !== undefined) {
    parts.push(s.delta ? t("Fixed, the object's score goes from {before} to {after}.", { before: pct(s.before), after: pct(s.after) }) : t("Fixed on its own, it does not move the object's score."));
    if (s.gates_opened) parts.push(t("{n, plural, one {# wave gate opens} other {# wave gates open}}.", { n: s.gates_opened }));
  }
  if (im.blocks_load && im.downstream.length) parts.push(t("It blocks the load; {objects} load after it.", { objects: im.downstream.map(formatModuleName).join(", ") }));
  else if (im.blocks_load) parts.push(t("It blocks the load."));
  if (!parts.length) return { label, value: t("Unknown: the impact model has no entry for this rule."), unknown: true };
  return { label, value: parts.join(" ") };
}

function prediction(p: IntelPrediction): Row {
  const label = t("Predicted load");
  if (p.state === "no_shadow_load") return { label, value: t("No shadow load yet."), unknown: true };
  if (p.state === "unreadable") return { label, value: t("Unknown: the shadow load could not be read."), unknown: true };
  if (p.state === "no_failure_predicted") return { label, value: t("The shadow load predicts none of these records fails the load.") };
  const g = p.groups[0];
  const head = t("{n} of {of} failing records are predicted to fail the load.", { n: whole(p.records ?? 0), of: whole(p.of ?? 0) });
  if (!g) return { label, value: head };
  const msg = g.message?.class ? ` ${g.learned_from_log ? t("SAP message {cls} {no}, learned from past load logs.", { cls: g.message.class, no: g.message.number ?? "" }) : t("SAP message {cls} {no}.", { cls: g.message.class, no: g.message.number ?? "" })}` : "";
  return { label, value: `${head} ${g.words ?? g.predictor}${g.target_table ? ` (${g.target_table}${g.target_field ? `.${g.target_field}` : ""})` : ""}.${msg}` };
}

const ops = (steps: Record<string, unknown>[]) => steps.map((s) => String(s.op ?? "")).join(", ");

function fix(f: IntelFix, mt: MoveText, messageId: string | null): Row {
  const label = t("Fix draft");
  const from = valuesFrom(f.basis);
  if (f.status === "pending" || f.status === "approved" || f.status === "rejected") {
    const word = f.status === "approved" ? t("Approved") : f.status === "rejected" ? t("Rejected") : t("Waiting for a second person");
    const v = f.verification;
    if (!f.steps.length && f.instruction) return { label, value: `${word}. ${messageId ? mt(`${messageId}.fix`, f.instruction) : f.instruction}` };
    const bits = [word];
    if (f.steps.length) bits.push(fixKindText(f.kind) || ops(f.steps));
    if (from) bits.push(t("values from {source}", { source: from }));
    if (v) bits.push(t("verified: {fixed} of {failing} fixed, {broken} broken", { fixed: whole(v.fixed), failing: whole(v.failing), broken: whole(v.broken) }));
    if (f.confidence) bits.push(t("confidence {level}", { level: f.confidence === "high" ? t("High") : f.confidence === "medium" ? t("Medium") : t("Low") }));
    return { label, value: bits.join("; ") };
  }
  if (f.status === "engine") return { label, value: from ? t("Meridian derives the fix as the rule runs, from {source}.", { source: from }) : t("Meridian derives the fix as the rule runs.") };
  if (f.status === "derivable") return { label, value: from ? t("A fix can be derived from {source}. Draft it to verify it.", { source: from }) : t("A fix can be derived. Draft it to verify it.") };
  if (f.status === "not_drafted") return { label, value: t("Not drafted yet."), unknown: true };
  return { label, value: noFixText(f.reason), unknown: true };
}

/** The rows of a loaded card, in the order they read. */
export function intelRows(d: FindingIntel, mt: MoveText): Row[] {
  const messageId = typeof d.root_cause.detail.message_id === "string" ? d.root_cause.detail.message_id : null;
  return [cause(d.root_cause, mt), impact(d.impact), prediction(d.prediction), fix(d.fix, mt, messageId)];
}

/** The card's `intel` for one finding of one run; undefined when the finding names no run (nothing to read). */
export function useFindingIntel(versionId: string | null | undefined, checkId: string): FindingIntelView | undefined {
  useInterfaceLang();
  const fx = useFixture();
  const mt = useMoveText();
  const q = useQuery({ queryKey: ["v2", "finding-intel", fx, versionId, checkId], queryFn: () => getFindingIntel(versionId as string, checkId),
    enabled: !!versionId && !!checkId, retry: false, staleTime: 60_000 });
  if (!versionId) return undefined;
  const base = { label: t("What Meridian knows about this finding") };
  if (q.isPending) return { ...base, state: "loading", loadingLabel: t("Reading the root cause, impact and predicted load") };
  if (q.isError || !q.data) return { ...base, state: "error", errorLabel: t("The root cause, impact and predicted load could not be read."), retry: { label: t("Try again"), onRetry: () => void q.refetch() } };
  return { ...base, state: "ready", rows: intelRows(q.data, mt) };
}

/** The shared finding card with its intelligence read for one run's finding (a hook cannot follow an early return,
 * so screens render this in place of FindingCard). */
export function IntelFindingCard({ versionId, checkId, ...card }: FindingCardProps & { versionId: string | null | undefined; checkId: string }) {
  const intel = useFindingIntel(versionId, checkId);
  return <FindingCard {...card} intel={intel} />;
}

/** A move finding's id in findings: move:<model>:<check>:<table> (api/services/migration/move_issues.check_id). */
export const moveCheckId = (messageId: string, id: string, table: string) => `move:${messageId.split(".")[1] ?? ""}:${id}:${table}`;
