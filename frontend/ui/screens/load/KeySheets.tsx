"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { createScenario, putMappingRule, putOverride, type Collision, type KeyObjectId, type MappingRule, type OverrideAction, type ScenarioKind, type Strategy } from "@/lib/api/v2/key-forecast";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Button, ErrorState, Field, Input, Select, Skeleton, Toggle, useSheet, useToast } from "@/ui/kit";
import { actionWords, kindName, objectName, OBJECTS, strategyWords } from "./keyText";

const STRATEGIES: Strategy[] = ["keep", "offset", "external_range", "renumber_internal"];

function useSystems() {
  const fx = useFixture();
  return useQuery({ queryKey: ["v2", "systems", fx], queryFn: getSystemsExtended, staleTime: 30000 });
}

/** New forecast: what is merged into what, and which objects. Opens with the target and source it was asked for, all four objects ticked. */
export function ScenarioSheet({ arg }: { arg?: { target?: string; source?: string } | null }) {
  const sheet = useSheet();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const fx = useFixture();
  const can = useCan();
  const sys = useSystems();
  const list = (sys.data ?? []).filter((s) => s.system_type !== "successfactors");
  const [name, setName] = useState("");
  const [kind, setKind] = useState<ScenarioKind>("system");
  const [target, setTarget] = useState(arg?.target ?? "");
  const [org, setOrg] = useState("");
  const [sources, setSources] = useState<string[]>(arg?.source ? [arg.source] : []);
  const [sourceOrg, setSourceOrg] = useState("");
  const [objects, setObjects] = useState<KeyObjectId[]>(OBJECTS);
  const targetId = target || list[0]?.id || "";
  const orgKind = kind !== "system";
  const sameSystem = (sources.length === 0 ? [] : sources).includes(targetId);
  const problem = !name.trim() ? t("Give the forecast a name.") : sources.length === 0 ? t("Pick at least one source.") : objects.length === 0 ? t("Pick at least one object.")
    : orgKind && !org.trim() ? (kind === "plant" ? t("Name the target plant.") : t("Name the target company code.")) : sameSystem && !orgKind ? t("A system cannot be merged into itself.") : "";
  const save = useMutation({
    mutationFn: () => createScenario({ name: name.trim(), kind, target: { system_id: targetId, ...(orgKind ? { org: org.trim() } : {}) }, sources: sources.map((s) => ({ system_id: s, ...(orgKind && sourceOrg.trim() ? { org: sourceOrg.split(/[\s,]+/).filter(Boolean) } : {}) })), objects }),
    onSuccess: (s) => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The forecast was created."), "good"); sheet.close(); router.push(withFixture(`/load/keys/${s.id}`, fx)); },
    onError: (e) => toast(errorSentence(e, t("The forecast was not created.")), "bad"),
  });
  if (sys.isPending) return <Skeleton lines={5} label={t("Loading the systems")} />;
  if (sys.isError) return <ErrorState heading={t("The systems could not be loaded")} retryLabel={t("Try again")} onRetry={() => void sys.refetch()} />;
  const opts = list.map((s) => ({ value: s.id, label: s.name }));
  return (
    <div className="mx-rules-form">
      <h2 className="mx-card-t">{t("New key forecast")}</h2>
      <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={t("What is merged")}><Select value={kind} onChange={(e) => setKind(e.target.value as ScenarioKind)} options={(["system", "company_code", "plant"] as ScenarioKind[]).map((k) => ({ value: k, label: kindName(k) }))} /></Field>
      <Field label={t("Target system")}><Select value={targetId} onChange={(e) => setTarget(e.target.value)} options={opts.length ? opts : [{ value: "", label: t("No system connected") }]} /></Field>
      {orgKind ? <Field label={kind === "plant" ? t("Target plant") : t("Target company code")}><Input value={org} onChange={(e) => setOrg(e.target.value)} /></Field> : null}
      <fieldset className="mx-col"><legend className="mx-cap">{t("Sources")}</legend>
        {list.map((s) => <Toggle key={s.id} label={s.name} checked={sources.includes(s.id)} onChange={(on) => setSources(on ? [...sources, s.id] : sources.filter((x) => x !== s.id))} />)}
      </fieldset>
      {orgKind ? <Field label={kind === "plant" ? t("Source plants") : t("Source company codes")} hint={t("Separate values with a comma.")}><Input value={sourceOrg} onChange={(e) => setSourceOrg(e.target.value)} /></Field> : null}
      <fieldset className="mx-col"><legend className="mx-cap">{t("Objects")}</legend>
        {OBJECTS.map((o) => <Toggle key={o} label={objectName(o)} checked={objects.includes(o)} onChange={(on) => setObjects(on ? [...objects, o] : objects.filter((x) => x !== o))} />)}
      </fieldset>
      {problem ? <p role="status" className="mx-muted">{problem}</p> : null}
      <Button variant="primary" disabled={!can("analyse") || !!problem || save.isPending} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => save.mutate()}>{t("Create the forecast")}</Button>
    </div>
  );
}

/** Decide one colliding number: map it to an existing one, give it a new one, keep it, or leave it out. */
export function OverrideSheet({ arg }: { arg: { scenarioId: string; object: string; collision: Collision } }) {
  const sheet = useSheet();
  const toast = useToast();
  const qc = useQueryClient();
  const can = useCan();
  const c = arg.collision;
  const [action, setAction] = useState<OverrideAction>(c.target_key ? "map_to_existing" : "new_number");
  const [target, setTarget] = useState(c.override?.target_key ?? c.proposed_target_key ?? c.target_key ?? "");
  const [note, setNote] = useState(c.override?.note ?? "");
  const needsKey = action === "map_to_existing" || action === "new_number";
  const save = useMutation({
    mutationFn: () => putOverride(arg.scenarioId, { object: arg.object, source_system_id: c.source_system_id, source_key: c.source_key, action, ...(needsKey ? { target_key: target.trim() } : {}), note: note.trim() || undefined }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The decision was saved. Someone else confirms it."), "good"); sheet.close(); },
    onError: (e) => toast(errorSentence(e, t("The change was not saved.")), "bad"),
  });
  return (
    <div className="mx-rules-form">
      <h2 className="mx-card-t">{t("Decide a number")}</h2>
      <p><code className="mx-code">{c.source_key}</code></p>
      <Field label={t("Decision")}><Select value={action} onChange={(e) => setAction(e.target.value as OverrideAction)} options={(["map_to_existing", "new_number", "keep", "exclude"] as OverrideAction[]).map((a) => ({ value: a, label: actionWords(a) }))} /></Field>
      {needsKey ? <Field label={t("Number in the target")}><Input value={target} onChange={(e) => setTarget(e.target.value)} /></Field> : null}
      <Field label={t("Note")}><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <Button variant="primary" disabled={!can("analyse") || (needsKey && !target.trim()) || save.isPending} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => save.mutate()}>{t("Save the decision")}</Button>
    </div>
  );
}

/** Change the strategy of one group. Opens with the strategy the forecast proposed. */
export function RuleSheet2({ arg }: { arg: { scenarioId: string; rule: MappingRule } }) {
  const sheet = useSheet();
  const toast = useToast();
  const qc = useQueryClient();
  const can = useCan();
  const r = arg.rule;
  const [strategy, setStrategy] = useState<Strategy>(r.strategy);
  const [offset, setOffset] = useState(String(r.params.offset ?? ""));
  const [range, setRange] = useState(String(r.params.range ?? ""));
  const params = strategy === "offset" ? { offset: Number(offset) } : strategy === "external_range" ? { range, ...(offset ? { offset: Number(offset) } : {}) } : strategy === "renumber_internal" ? { range } : {};
  const bad = (strategy === "offset" && !(Number(offset) > 0)) || ((strategy === "external_range" || strategy === "renumber_internal") && !range.trim());
  const save = useMutation({
    mutationFn: () => putMappingRule(arg.scenarioId, { object: r.object, source_system_id: r.source_system_id, group_value: r.group_value, strategy, params }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The rule was changed. Someone else confirms it."), "good"); sheet.close(); },
    onError: (e) => toast(errorSentence(e, t("The change was not saved.")), "bad"),
  });
  return (
    <div className="mx-rules-form">
      <h2 className="mx-card-t">{t("Change a mapping rule")}</h2>
      <p>{objectName(r.object)}{r.group_value ? `, ${r.group_value}` : ""}</p>
      <Field label={t("Strategy")}><Select value={strategy} onChange={(e) => setStrategy(e.target.value as Strategy)} options={STRATEGIES.map((s) => ({ value: s, label: strategyWords(s, { offset: offset || "n", range: range || "n" }) }))} /></Field>
      {strategy === "offset" || strategy === "external_range" ? <Field label={t("Shift by")}><Input type="number" value={offset} onChange={(e) => setOffset(e.target.value)} /></Field> : null}
      {strategy === "external_range" || strategy === "renumber_internal" ? <Field label={t("Number range")}><Input value={range} onChange={(e) => setRange(e.target.value)} /></Field> : null}
      <Button variant="primary" disabled={!can("analyse") || bad || save.isPending} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => save.mutate()}>{t("Save the rule")}</Button>
    </div>
  );
}
