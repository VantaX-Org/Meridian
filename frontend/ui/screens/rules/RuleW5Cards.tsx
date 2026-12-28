"use client";

import "./w5.css";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { getRuleTests, reviewOf409 } from "@/lib/api/v2/rule-gate";
import { deleteEntry, getRuleLayers, listLayers, listOverrides, saveEntry, type EntryAction, type Layer, type LayerRow, type Override } from "@/lib/api/v2/rule-packs";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, Field, FieldChip, Select, Skeleton, useSheet, useToast } from "@/ui/kit";
import { sevLabel } from "./format";
import { useRuleText } from "@/lib/v2/sys-queries";

const is404 = (e: unknown) => (e as { response?: { status?: number } } | null)?.response?.status === 404;
const kindText = (k: string) => (k === "real_fail" ? t("A record it flags") : k === "real_pass" ? t("A record it passes") : k === "out_of_scope" ? t("A record it does not judge") : t("A changed record it flags"));

/** The stored tests of a rule written in plain language, and what the last replay said. Hidden when the server has no tests. */
export function RuleTestsCard({ id }: { id: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["rule-tests", fx, id], queryFn: () => getRuleTests(id), retry: false });
  if (is404(q.error)) return null;
  if (q.isLoading) return <Skeleton lines={3} label={t("Loading tests")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The tests could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const r = q.data.last_replay;
  return (
    <Card title={t("Tests")} sub={t("Records the author confirmed when the rule was written")}>
      {q.data.items.length ? (
        <>
          <ul className="mx-list" aria-label={t("Tests")}>{q.data.items.map((x) => <li key={x.id}>{kindText(x.kind)}: <span className="w5-mono">{x.record_key ?? t("n/a")}</span>, {x.expected === "pass" ? t("should pass") : x.expected === "fail" ? t("should fail") : t("not judged")}</li>)}</ul>
          {r ? <p role="status"><Badge tone={r.ok ? "go" : "stop"}>{r.ok ? t("Passed") : t("Failed")}</Badge> {r.ok ? t("The last replay gave the same answers.") : t("The last replay changed {n} answers.", { n: r.changed ?? 0 })}{r.stale ? ` ${t("{n} tests are out of date because their records changed or were purged.", { n: r.stale })}` : ""}</p> : null}
        </>
      ) : <EmptyState heading={t("No tests are stored for this rule")} body={t("Rules written in plain language keep the records their author confirmed.")} />}
    </Card>
  );
}

const actionText = (e: Override | null) => (!e || !e.action ? t("Inherits") : e.action === "disable" ? t("Off") : e.action === "severity" ? t("Severity {s}", { s: sevLabel(e.severity) }) : t("Own definition"));

/** The small sheet that sets one layer's entry for a rule. A change of the rule's logic is a new rule and goes to sample review. */
export function LayerEntrySheet({ arg }: { arg: { ruleId: string; layer: Pick<Layer, "id" | "kind" | "code">; entry: Override | null } }) {
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const can = useCan();
  const [action, setAction] = useState<"inherit" | EntryAction>(arg.entry?.action === "body" ? "inherit" : (arg.entry?.action ?? "inherit"));
  const [sev, setSev] = useState(arg.entry?.severity ?? "high");
  const done = () => { void qc.invalidateQueries({ queryKey: ["rule-layers"] }); sheet.close(); };
  const save = useMutation({
    mutationFn: () => (action === "inherit" ? deleteEntry(arg.ruleId, arg.layer.id) : saveEntry(arg.ruleId, arg.layer.id, { action, severity: action === "severity" ? sev : null })),
    onSuccess: done,
    onError: (e) => { const r = reviewOf409(e); if (r) sheet.open("rule-gate-review", { id: r.id }); else toast(errorSentence(e, t("The layer could not be saved.")), "bad"); },
  });
  const allowed = can("manage_rules");
  return (
    <div className="mx-col">
      <h2 className="mx-card-t">{t("{rule} for {layer}", { rule: arg.ruleId, layer: `${arg.layer.kind === "region" ? t("Region") : t("Country")} ${arg.layer.code}` })}</h2>
      <Field label={t("In this layer")}><Select value={action} onChange={(e) => setAction(e.target.value as typeof action)} options={[{ value: "inherit", label: t("Inherits from the layer above") }, { value: "disable", label: t("Switched off") }, { value: "severity", label: t("Another severity") }]} /></Field>
      {action === "severity" ? <Field label={t("Severity")}><Select value={sev} onChange={(e) => setSev(e.target.value)} options={["critical", "high", "medium", "low"].map((s) => ({ value: s, label: sevLabel(s) }))} /></Field> : null}
      <Button variant="primary" disabled={!allowed || save.isPending} title={allowed ? undefined : roleReason("manage_rules")} onClick={() => save.mutate()}>{t("Save")}</Button>
    </div>
  );
}

/** Global, region and country settings of one rule, each marked when it overrides the layer above. Hidden when the server has no layers. */
export function RuleLayersCard({ id }: { id: string }) {
  const fx = useFixture();
  const sheet = useSheet();
  const can = useCan();
  const q = useQuery({ queryKey: ["rule-layers", fx, id], queryFn: () => getRuleLayers(id), retry: false });
  const l = useQuery({ queryKey: ["pack", fx, "layers"], queryFn: listLayers, retry: false });
  if (is404(q.error)) return null;
  if (q.isLoading || l.isLoading) return <Skeleton lines={3} label={t("Loading layers")} />;
  if (q.isError || l.isError || !q.data || !l.data) return <ErrorState heading={t("The layers could not be loaded")} retryLabel={t("Try again")} onRetry={() => { void q.refetch(); void l.refetch(); }} />;
  const r = q.data;
  if (!r.org_field) return <Card title={t("Layers")}><p className="mx-muted">{t("This rule can only be set globally: its table has no company code, plant, country, valuation area, sales organisation or purchasing organisation.")}</p></Card>;
  const rows: LayerRow[] = [...r.regions, ...r.countries];
  return (
    <Card title={t("Layers")} sub={t("The most specific layer wins. Set by {field}.", { field: r.org_field })}>
      {!l.data.enabled ? <p className="mx-muted">{t("Layers are off: only the global layer applies.")}</p> : null}
      <ul className="mx-list" aria-label={t("Layers")}>
        <li><strong>{t("Global")}</strong>: {r.global.enabled ? t("On") : t("Off")}{r.global.severity ? `, ${sevLabel(r.global.severity)}` : ""}</li>
        {rows.map((x) => {
          const e = x.entry;
          return (
            <li key={x.layer_id} className="w5-verdicts">
              <strong>{x.kind === "region" ? t("Region") : t("Country")} {x.code}</strong>: {actionText(e)}
              {e?.action ? <Badge tone="info">{x.kind === "region" ? t("Overrides {layer}", { layer: t("Global") }) : t("Overrides {layer}", { layer: t("the layer above") })}</Badge> : null}
              {e?.origin_pack ? <span className="mx-muted">{t("From pack {name}", { name: e.origin_pack })}</span> : null}
              {e?.changed_locally ? <Badge tone="watch">{t("Changed here since import")}</Badge> : null}
              <Button variant="ghost" disabled={!can("manage_rules")} title={can("manage_rules") ? undefined : roleReason("manage_rules")} onClick={() => sheet.open("rule-layer-edit", { ruleId: id, layer: { id: x.layer_id, kind: x.kind, code: x.code }, entry: e })}>{t("Edit")}</Button>
            </li>
          );
        })}
      </ul>
      {!rows.length ? <p className="mx-muted">{t("No region or country layers yet.")}</p> : null}
    </Card>
  );
}

/** Every layer override with where it came from, newest pack first. A filter narrows it to one layer. Hidden when the server has no layers. */
export function OverridesCard() {
  const fx = useFixture();
  const [layer, setLayer] = useState("");
  const q = useQuery({ queryKey: ["rule-layers", fx, "overrides"], queryFn: () => listOverrides(), retry: false });
  const l = useQuery({ queryKey: ["pack", fx, "layers"], queryFn: listLayers, retry: false });
  const ruleText = useRuleText();
  if (is404(q.error)) return null;
  if (q.isLoading) return <Skeleton lines={3} label={t("Loading overrides")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The overrides could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const rows = q.data.items.filter((o) => !layer || o.layer === layer);
  return (
    <Card title={t("Overrides")} sub={t("{n} rules differ in a region or country", { n: new Set(rows.map((r) => r.rule_id)).size })}>
      <Field label={t("Has overrides in")}><Select value={layer} onChange={(e) => setLayer(e.target.value)} options={[{ value: "", label: t("Any layer") }, ...(l.data?.items ?? []).map((x) => ({ value: `${x.kind}:${x.code}`, label: `${x.kind === "region" ? t("Region") : t("Country")} ${x.code}` }))]} /></Field>
      {rows.length ? (
        <DataTable<Override> label={t("Overrides")} rows={rows} rowKey={(r) => `${r.rule_id}${r.layer}`} columns={[
          { key: "r", label: t("Rule"), render: (r) => <FieldChip code={r.rule_id} description={ruleText(r.rule_id)} /> },
          { key: "l", label: t("Layer"), render: (r) => r.layer },
          { key: "a", label: t("Change"), render: (r) => (r.action === "disable" ? t("Switched off") : r.action === "severity" ? t("Severity {s}", { s: sevLabel(r.severity) }) : t("Own definition")) },
          { key: "p", label: t("From"), render: (r) => (r.origin_pack ? t("From pack {name}", { name: r.origin_pack }) : t("Set here")) },
          { key: "c", label: t("Status"), render: (r) => (r.changed_locally ? t("Changed here since import") : "") },
        ]} />
      ) : <EmptyState heading={t("No rule has an override")} body={t("Layers and imported packs show their overrides here.")} />}
    </Card>
  );
}
