"use client";

/** The object overview's supporting parts: the score receipt, the old-run action gate, the monitor strip,
 *  Aletheia's findings for this object with their actions, and the related objects. */
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getSentinel, type EngineOffReason, type SentinelBasis, type SentinelVerdict } from "@/lib/api/v2/aletheia-engine";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { createRuleBatch, getFindings, markActed, type AletheiaFinding } from "@/lib/api/v2/insights";
import { putOwner } from "@/lib/api/v2/mdm";
import { getConformance } from "@/lib/api/v2/normalisation";
import { draftTunedVersion } from "@/lib/api/v2/pilot";
import { getObjectMonitor, type Freshness } from "@/lib/api/v2/run-ops";
import type { Receipt } from "@/lib/api/v2/types";
import { formatDate } from "@/lib/format";
import { useAssignable } from "@/lib/v2/approvals-queries";
import { describeCron } from "@/lib/v2/cron";
import { failureText } from "@/lib/v2/errors";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import { moneyCompactText } from "@/lib/v2/labels";
import { notFound, useRelated } from "@/lib/v2/roles-queries";
import { describeField } from "@/lib/v2/sap-fields";
import { DASH, f1, int, pct1 } from "@/lib/v2/score";
import { AletheiaMark, Badge, Button, Card, DataTable, EvidenceNote, FieldChip, KpiStrip, Select, Skeleton, useToast } from "@/ui/kit";
import { objectPath } from "../object-tabs/TabFrame";

/** "How {score} is made": the receipt behind the score, folded under the ring. */
export function ScoreReceipt({ receipt }: { receipt: Receipt | undefined }) {
  if (!receipt) return null;
  const sw = receipt.severity_weights;
  return (
    <details className="mx-receipt" data-testid="score-receipt">
      <summary>{t("How {score} is made", { score: f1(receipt.score) })}</summary>
      <p className="mx-muted">{receipt.formula}</p>
      <KpiStrip label={t("Score receipt")} cells={[
        { label: t("Records checked"), value: int(receipt.records_checked) },
        { label: t("Rules measured"), value: int(receipt.rules_measured) },
        { label: t("Coverage"), value: pct1(receipt.coverage), note: receipt.low_confidence ? t("Low confidence") : undefined },
        { label: t("Weighted score"), value: f1(receipt.weighted), note: receipt.capped ? t("Held at {cap}", { cap: receipt.cap_level ?? DASH }) : undefined },
      ]} />
      <DataTable
        label={t("Score by dimension")}
        rowKey={(d) => d.key}
        rows={receipt.dimensions}
        columns={[
          { key: "label", label: t("Dimension") },
          { key: "weight", label: t("Weight"), align: "end", render: (d) => pct1(d.weight) },
          { key: "score", label: t("Score"), align: "end", render: (d) => f1(d.score) },
          { key: "points", label: t("Points"), align: "end", render: (d) => f1(d.points) },
          { key: "rules_measured", label: t("Rules measured"), align: "end", render: (d) => int(d.rules_measured) },
        ]}
      />
      <p className="mx-muted">
        {t("Severity weights: critical {c}, high {h}, medium {m}, low {l}.", { c: sw.critical, h: sw.high, m: sw.medium, l: sw.low })} {receipt.cap_rule}
      </p>
      {receipt.breaches.length ? (
        <DataTable
          label={t("Critical rules over tolerance")}
          rowKey={(b) => b.check_id}
          rows={receipt.breaches}
          columns={[
            { key: "check_id", label: t("Rule"), render: (b) => <FieldChip code={b.check_id} description={b.name} /> },
            { key: "failing", label: t("Failing records"), align: "end", render: (b) => int(b.failing) },
            { key: "pct", label: t("Failing share"), align: "end", render: (b) => pct1(b.pct) },
          ]}
        />
      ) : null}
    </details>
  );
}

/** Actions act on the current run only: on an older run they show disabled with the reason (links too, through inert). */
export function OldRunGate({ runId, latest, children }: { runId: string | null; latest: string | null; children: ReactNode }) {
  if (!latest || !runId || runId === latest) return <>{children}</>;
  const reason = t("Open the current run to act");
  return (
    <fieldset className="mx-gate" disabled title={reason} data-testid="action-gate">
      <p className="mx-muted" data-testid="action-gate-reason">{reason}</p>
      <div inert>{children}</div>
    </fieldset>
  );
}

const FRESH: Record<Freshness, { label: () => string; tone?: "good" | "bad" }> = {
  fresh: { label: () => t("Fresh"), tone: "good" },
  due: { label: () => t("Due") },
  stale: { label: () => t("Stale"), tone: "bad" },
  failed: { label: () => t("Failed"), tone: "bad" },
  paused: { label: () => t("Paused") },
  manual: { label: () => t("Manual") },
};

/** Cadence, freshness and drift since the baseline run (GET /objects/{module}/monitor). Nothing before a first run. */
export function MonitorStrip({ module }: { module: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["object-monitor", fx, module], queryFn: () => getObjectMonitor(module), retry: (n, e) => !notFound(e) && n < 1, staleTime: 60_000 });
  const m = q.data;
  if (q.isLoading) return <Card title={t("Monitor")}><Skeleton lines={2} label={t("Loading the monitor")} /></Card>;
  if (!m) return null;
  const f = FRESH[m.freshness];
  return (
    <Card title={t("Monitor")} action={<Badge tone={f.tone}>{f.label()}</Badge>}>
      <div data-testid="monitor-strip">
        <KpiStrip label={t("Monitor")} cells={[
          { label: t("Last run"), value: m.last_run_at ? formatDate(m.last_run_at, "datetime") : null, note: m.requested_by_label ?? m.trigger ?? undefined },
          { label: t("Next run"), value: m.next_run_at ? formatDate(m.next_run_at, "datetime") : null, note: m.cadence.cron ? describeCron(m.cadence.cron) : t("No schedule") },
          { label: t("Newly failing"), value: int(m.drift.new_failing), note: t("{n} rules", { n: m.drift.newly_failing_rule_count }) },
          { label: t("Recovered"), value: int(m.drift.recovered), note: t("{n} rules", { n: m.drift.recovered_rule_count }) },
        ]} />
      </div>
    </Card>
  );
}

const VERDICT: Record<SentinelVerdict, { label: () => string; text: () => string; tone: "aletheia" | "watch" | "go" | "neutral" }> = {
  novel: { label: () => t("Novel"), text: () => t("The spiking sentinel senses the latest run is new. It does not say why; the findings below do."), tone: "aletheia" },
  drift: { label: () => t("Drift"), text: () => t("A measure on the latest run is outside the range Aletheia learned from earlier runs."), tone: "watch" },
  unusual: { label: () => t("Unusual"), text: () => t("A measure on the latest run is far from the runs before it."), tone: "watch" },
  steady: { label: () => t("Steady"), text: () => t("The latest run looks like the runs before it."), tone: "go" },
  too_few_runs: { label: () => t("Too few runs"), text: () => t("The sentinel needs at least four runs of this object."), tone: "neutral" },
};

const engineOff = (r?: EngineOffReason | null) => ({
  too_few_runs: t("Too few runs to learn from yet."), not_configured: t("The engine is not set up."), unreachable: t("The engine cannot be reached."),
  no_token: t("The engine has no access token."), licence_invalid: t("The engine licence is not valid."), engine_error: t("The engine returned an error."),
  engine_upgrade_needed: t("This needs a newer engine than the one installed."), not_applicable: t("The engine has no reading for this."),
}[r ?? "engine_error"]);

/** Does the latest run look like the runs before it? Spiking novelty, learned drift and the deterministic z-score
 *  on this object's run trend (GET /aletheia/sentinel), each with its evidence and why it is off when it is. */
export function SentinelCard({ module }: { module: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["object-sentinel", fx, module], queryFn: () => getSentinel(module), retry: (n, e) => !notFound(e) && n < 1, staleTime: 60_000 });
  const s = q.data;
  if (q.isLoading) return <Card title={t("Sentinel")}><Skeleton lines={3} label={t("Loading the sentinel")} /></Card>;
  if (!s || !s.latest) return null;
  const v = VERDICT[s.verdict];
  const metric = (m: string) => s.labels[m] ?? m;
  const layers = [
    { id: "novelty", name: t("Novelty (spiking network)"), on: s.novelty.available, why: engineOff(s.novelty.reason), found: s.novelty.surprises.length, ev: s.novelty.evidence },
    { id: "drift", name: t("Drift (learned range)"), on: s.drift.available, why: engineOff(s.drift.reason), found: s.drift.ranges.filter((r) => r.outside).length, ev: s.drift.evidence },
    { id: "deterministic", name: t("Deviation (z-score)"), on: s.deterministic.available, why: t("Too few runs to learn from yet."), found: s.deterministic.anomalies.length, ev: s.deterministic.evidence },
  ];
  return (
    <Card title={t("Sentinel")} sub={t("{run}: {text}", { run: s.latest.label ?? DASH, text: v.text() })} action={<><AletheiaMark /> <Badge tone={v.tone}>{v.label()}</Badge></>}>
      <div data-testid="sentinel-card">
        {s.basis.length ? (
          <DataTable<SentinelBasis>
            label={t("What the sentinel saw")}
            rowKey={(b) => b.metric}
            rows={s.basis}
            height={160}
            columns={[
              { key: "metric", label: t("Measure"), render: (b) => metric(b.metric) },
              { key: "expected", label: t("Expected"), align: "end", render: (b) => f1(b.expected) },
              { key: "observed", label: t("Observed"), align: "end", render: (b) => f1(b.observed) },
              { key: "z", label: t("Deviation"), align: "end", render: (b) => (b.z != null ? t("z {z}", { z: f1(b.z) }) : t("{low} to {high}", { low: f1(b.low), high: f1(b.high) })) },
            ]}
          />
        ) : null}
        <DataTable
          label={t("Sentinel layers")}
          rowKey={(l) => l.id}
          rows={layers}
          height={140}
          columns={[
            { key: "name", label: t("Layer"), render: (l) => l.name },
            { key: "on", label: t("Status"), render: (l) => (l.on ? <Badge tone="go">{t("On")}</Badge> : <span className="mx-muted">{l.why}</span>) },
            { key: "found", label: t("Flagged runs"), align: "end", render: (l) => (l.on ? int(l.found) : DASH) },
          ]}
        />
        {layers.map((l) => <EvidenceNote key={l.id} ev={l.ev} testId={`sentinel-evidence-${l.id}`} />)}
      </div>
    </Card>
  );
}

const RELATION: Record<"upstream" | "downstream" | "shared-reference", () => string> = {
  upstream: () => t("Upstream"),
  downstream: () => t("Downstream"),
  "shared-reference": () => t("Shares reference data"),
};

/** Objects that feed this one or depend on it, with their open critical rules. */
export function RelatedObjects({ system, module }: { system: string; module: string }) {
  const fx = useFixture();
  const q = useRelated(module);
  const rel = q.data;
  if (q.isLoading) return <Card title={t("Related objects")}><Skeleton lines={3} label={t("Loading related objects")} /></Card>;
  if (!rel || !rel.related.length) return null;
  return (
    <Card title={t("Related objects")} sub={rel.fix_hint?.sentence}>
      <DataTable
        label={t("Related objects")}
        rowKey={(r) => r.module}
        rows={rel.related}
        columns={[
          { key: "label", label: t("Object"), render: (r) => <a href={withFixture(objectPath(system, r.module), fx)}>{r.label}</a> },
          { key: "relation", label: t("Relation"), render: (r) => RELATION[r.relation]() },
          { key: "open_criticals", label: t("Open critical rules"), align: "end", render: (r) => int(r.open_criticals) },
        ]}
      />
    </Card>
  );
}

const ACTION_LABEL = { across: () => t("Review across systems"), tune: () => t("Draft tuned version"), cleanse: () => t("Draft cleansing batch"), open: () => t("Open rule"), merge: () => t("Review duplicates"), assign: () => t("Assign owner") };
const ACTION_DONE = { tune: () => t("Tuned rule version drafted"), cleanse: () => t("Cleansing batch drafted"), assign: () => t("Owner assigned") };
const ACTION_NEEDS = { tune: "manage_rules", cleanse: "apply" } as const;

/** Aletheia's findings for this object, ranked by score impact, each with the one action that moves it. */
export function FindingsCard({ system, module, latest }: { system: string; module: string; latest: boolean }) {
  const fx = useFixture();
  const queryKey = ["object-findings", fx, module];
  const q = useQuery({ queryKey, queryFn: () => getFindings(module), staleTime: 60_000, retry: false });
  const rows = q.data?.findings ?? [];
  if (q.isLoading) return <Card title={t("Aletheia found")}><Skeleton lines={3} label={t("Loading the findings")} /></Card>;
  if (!rows.length) return null;
  return (
    <Card title={t("Aletheia found")} sub={t("Ranked by score impact, from the latest run of each object")}>
      <DataTable
        label={t("Aletheia found")}
        rowKey={(f) => f.id}
        rows={rows}
        columns={[
          { key: "name", label: t("Finding"), render: (f) => f.action.kind === "across"
            ? t("{n} pairs exist in more than one connected system", { n: int(f.action.pairs ?? f.affected) })
            : <><FieldChip code={f.check_id} description={f.name} />{f.field ? <> <FieldChip code={f.field} description={describeField(f.field) ?? undefined} /></> : null}</> },
          { key: "affected", label: t("Failing records"), align: "end", render: (f) => int(f.affected) },
          { key: "money", label: t("Money at risk"), align: "end", render: (f) => f.money.cost_at_risk != null ? moneyCompactText(f.money.cost_at_risk, f.money.currency) : <span className="mx-muted" title={t("No cost model covers this rule")}>{DASH}</span> },
          { key: "confidence", label: t("Confidence"), align: "end", render: (f) => f.confidence ? pct1(f.confidence.value) : <span className="mx-muted" title={t("Not measured yet")}>{DASH}</span> },
          { key: "action", label: t("Action"), render: (f) => latest ? <FindingAction f={f} system={system} queryKey={queryKey} /> : <span className="mx-muted">{t("Open the current run to act")}</span> },
        ]}
      />
    </Card>
  );
}

function FindingAction({ f, system, queryKey }: { f: AletheiaFinding; system: string; queryKey: unknown[] }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const session = useV2Session();
  const [done, setDone] = useState(false);
  const kind = f.action.kind;
  const act = useMutation({
    mutationFn: async () => {
      if (kind === "tune") await draftTunedVersion(f.check_id);
      else if (kind === "cleanse") await createRuleBatch(`${f.check_id} ${f.name}`.slice(0, 200), { module: f.module, check_id: f.check_id });
      return markActed({ module: f.module, check_id: f.check_id, action: kind });
    },
    onSuccess: () => { setDone(true); void qc.invalidateQueries({ queryKey }); },
    onError: () => toast(t("The change did not go through"), "bad"),
  });
  const mark = () => void markActed({ module: f.module, check_id: f.check_id, action: kind }).catch(() => undefined);
  if (kind === "assign") return <AssignAction f={f} queryKey={queryKey} />;
  if (kind === "open") return <Button variant="secondary" href={withFixture(`/r/${encodeURIComponent(f.check_id)}`, fx)}>{ACTION_LABEL.open()}</Button>;
  if (kind === "merge" || kind === "across") {
    const path = `${objectPath(system, f.module, "golden")}${kind === "across" ? "#across-systems" : ""}`;
    return <span onClick={mark}><Button variant="secondary" href={withFixture(path, fx)}>{ACTION_LABEL[kind]()}</Button></span>;
  }
  if (done) return <span className="mx-muted" role="status">{ACTION_DONE[kind]()}</span>;
  if (!session.can(ACTION_NEEDS[kind]) || session.shared || session.viewAs) return <span className="mx-muted">{t("Your role cannot do this")}</span>;
  return (
    <>
      <Button variant="secondary" title={act.isPending ? t("Working on it, wait for it to finish.") : ACTION_LABEL[kind]()} disabled={act.isPending} onClick={() => act.mutate()}>{ACTION_LABEL[kind]()}</Button>
      {act.isError ? <span role="alert" className="mx-muted"> {failureText(act.error)}</span> : null}
    </>
  );
}

/** Neither the rule nor its object has an owner: pick a person as the rule's owner (PUT /owners). Needs the assign permission. */
function AssignAction({ f, queryKey }: { f: AletheiaFinding; queryKey: unknown[] }) {
  const qc = useQueryClient();
  const toast = useToast();
  const session = useV2Session();
  const allowed = session.can("assign") && !session.shared && !session.viewAs;
  const people = useAssignable(allowed);
  const [who, setWho] = useState("");
  const [done, setDone] = useState(false);
  const act = useMutation({
    mutationFn: async () => {
      await putOwner("rule", f.check_id, who);
      return markActed({ module: f.module, check_id: f.check_id, action: "assign" });
    },
    onSuccess: () => { setDone(true); void qc.invalidateQueries({ queryKey }); },
    onError: () => toast(t("The change did not go through"), "bad"),
  });
  if (done) return <span className="mx-muted" role="status">{ACTION_DONE.assign()}</span>;
  if (!allowed) return <span className="mx-muted">{t("No owner. Someone with the assign permission can set one.")}</span>;
  return (
    <span className="mx-links">
      <Select
        value={who}
        onChange={(e) => setWho(e.target.value)}
        aria-label={t("Owner of {id}", { id: f.check_id })}
        options={[{ value: "", label: t("Choose") }, ...(people.data ?? []).map((p) => ({ value: p.id, label: p.name }))]}
      />
      <Button variant="secondary" title={act.isPending ? t("Working on it, wait for it to finish.") : !who ? t("Pick a person first.") : t("Assign this person to the role.")} disabled={!who || act.isPending} onClick={() => act.mutate()}>{t("Assign")}</Button>
      {act.isError ? <span role="alert" className="mx-muted">{failureText(act.error)}</span> : null}
    </span>
  );
}

/** Material only: how many descriptions follow the standard and how many units are in SAP's own codes. Hidden when nothing was measured. */
export function NormalisationStat({ module }: { module: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "norm-conformance", fx, module], queryFn: () => getConformance("material"), retry: false, staleTime: 60_000, enabled: module === "material_master" });
  if (module !== "material_master" || !q.data) return null;
  const sum = <T,>(rows: T[], f: (r: T) => number) => rows.reduce((n, r) => n + f(r), 0);
  const mt = Object.values(q.data.summary.material_types ?? {});
  const un = Object.values(q.data.summary.units ?? {});
  const d = { description: mt.length ? { total: sum(mt, (r) => r.total), conforming: sum(mt, (r) => r.conforming) } : null, units: un.length ? { total: sum(un, (r) => r.total), normalised: sum(un, (r) => r.normalised) } : null };
  const share = (a: number, b: number) => (b ? pct1(a / b) : DASH);
  return (
    <Card title={t("Wording")}>
      <dl className="mx-tiles" data-testid="normalisation-stat">
        {d.description ? <div><dt>{t("Descriptions that follow the standard: {p}", { p: share(d.description.conforming, d.description.total) })}</dt><dd><Button variant="ghost" href={withFixture("/work/proposals?group=NORM_DESC", fx)}>{t("Open the proposals")}</Button></dd></div> : null}
        {d.units ? <div><dt>{t("Units in SAP's own codes: {p}", { p: share(d.units.normalised, d.units.total) })}</dt><dd><Button variant="ghost" href={withFixture("/work/proposals?group=NORM_UOM", fx)}>{t("Open the proposals")}</Button></dd></div> : null}
      </dl>
    </Card>
  );
}
