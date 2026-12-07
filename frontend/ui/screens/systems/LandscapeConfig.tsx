"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { discoverFromRecords, getConfigLandscape, getModuleAlignment, type ConfigDiscoverSummary } from "@/lib/api/v2/setup-d";
import type { SystemConfigStatus, SystemConfigState } from "@/lib/api/config-load";
import type { AlignmentFinding } from "@/lib/api/config-intelligence";
import { useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { money, whole } from "@/lib/v2/format";
import { Badge, Button, Card, Confirm, DataTable, EmptyState, Field, FieldChip, Input, Select, SeverityPill, StatTile, useToast, type Column } from "@/ui/kit";
import type { Severity } from "@/ui/kit/SeverityStrip";
import { sevLabel } from "@/ui/screens/rules/format";
import { errMsg, Gate, typeLabel, when } from "./shared";

type Tone = "go" | "watch" | "stop" | "info" | "neutral";
const STATE: Record<SystemConfigState, [Tone, () => string]> = {
  loaded: ["go", () => t("Loaded")],
  with_gaps: ["watch", () => t("Loaded with gaps")],
  loading: ["info", () => t("Loading")],
  not_loaded: ["neutral", () => t("Not loaded")],
  failed: ["stop", () => t("Failed")],
  not_available: ["neutral", () => t("Not readable")],
};

/** GET /connectivity/config-load: the configuration load status of every active system. */
export function ConfigLandscapeCard() {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "config-landscape", fx], queryFn: getConfigLandscape, retry: false });
  const cols: Column<SystemConfigStatus>[] = [
    { key: "n", label: t("System"), render: (r) => <FieldChip code={r.system_id} description={r.name ?? t("No name")} />, sort: (r) => r.name ?? r.system_id },
    { key: "t", label: t("Type"), render: (r) => <FieldChip code={r.system_type} description={typeLabel(r.system_type)} /> },
    { key: "s", label: t("Status"), render: (r) => { const [tone, word] = STATE[r.status] ?? ["neutral", () => r.status]; return <Badge tone={tone}>{word()}</Badge>; } },
    { key: "a", label: t("Areas read"), align: "end", render: (r) => <span className="mx-num">{r.areas_total ? `${whole(r.areas_loaded)} / ${whole(r.areas_total)}` : "-"}</span> },
    { key: "w", label: t("Loaded"), render: (r) => (r.status === "loading" && r.current_area ? t("Reading {area}", { area: r.current_area }) : when(r.loaded_at)) },
    { key: "e", label: t("Problem"), render: (r) => (r.error ? <span className="mx-muted">{r.error}</span> : null) },
  ];
  return (
    <Card title={t("Configuration across the landscape")} sub={t("The latest configuration load of every active system.")}>
      <Gate q={q} empty={{ heading: t("The configuration status could not be read.") }}>
        {(d) => d.systems.length === 0 ? <EmptyState heading={t("No system to read configuration from.")} /> : (
          <>
            <p className="mx-muted">{t("{n} of {m} readable systems have their configuration loaded.", { n: d.loaded, m: d.total })}</p>
            <DataTable label={t("Configuration across the landscape")} rows={d.systems} rowKey={(r) => r.system_id} columns={cols} height={260} />
          </>
        )}
      </Gate>
    </Card>
  );
}

/** Module codes config_intelligence writes on its findings: SAP modules, the end-to-end processes, and cross-module checks. */
const MODULES: [string, () => string][] = [
  ["FI", () => t("Financial accounting")], ["MM", () => t("Materials management")], ["SD", () => t("Sales and distribution")],
  ["PP", () => t("Production planning")], ["PM", () => t("Plant maintenance")], ["PTP", () => t("Procure to pay")],
  ["OTC", () => t("Order to cash")], ["RTR", () => t("Record to report")], ["INT", () => t("Integration")], ["CROSS", () => t("Across modules")],
];

/** GET /config/alignment/{module}: the alignment findings of one module from the latest discovery. */
export function ModuleAlignmentCard() {
  const fx = useFixture();
  const [module, setModule] = useState(MODULES[0][0]);
  const q = useQuery({ queryKey: ["v2", "config-alignment-module", fx, module], queryFn: () => getModuleAlignment(module), retry: false });
  const cols: Column<AlignmentFinding>[] = [
    { key: "c", label: t("Check"), render: (r) => <FieldChip code={r.check_id} description={r.title} />, sort: (r) => r.check_id },
    { key: "s", label: t("Severity"), render: (r) => <SeverityPill sev={r.severity as Severity} label={sevLabel(r.severity)} /> },
    { key: "k", label: t("Category"), render: (r) => r.category },
    { key: "e", label: t("Affected elements"), render: (r) => r.affected_elements.join(", ") },
    { key: "r", label: t("Remediation"), render: (r) => <span className="mx-muted">{r.remediation}</span> },
  ];
  return (
    <Card title={t("Alignment by module")} sub={t("Where one module's configuration and its use in the data disagree.")}>
      <Field label={t("Module")}><Select value={module} onChange={(e) => setModule(e.target.value)} options={MODULES.map(([m, w]) => ({ value: m, label: `${m} ${w()}` }))} /></Field>
      <Gate q={q} empty={{ heading: t("No discovery has run for this module yet."), body: t("Discover the configuration first.") }}>
        {(d) => d.findings.length === 0 ? <EmptyState heading={t("No alignment findings for this module.")} /> : (
          <DataTable label={t("Alignment by module")} rows={d.findings} rowKey={(r) => r.check_id} columns={cols} height={280} />
        )}
      </Gate>
    </Card>
  );
}

const SAMPLE = '[{"BUKRS": "1000", "WERKS": "1000", "MTART": "FERT"}]';

/** Reads a JSON array, or CSV with a header row, into records. */
export function parseRecords(text: string): Record<string, unknown>[] {
  const s = text.trim();
  if (!s) return [];
  if (s.startsWith("[")) {
    const v: unknown = JSON.parse(s);
    return Array.isArray(v) ? v.filter((x): x is Record<string, unknown> => !!x && typeof x === "object") : [];
  }
  // ponytail: plain comma split, no quoted commas; use JSON for those.
  const [head, ...lines] = s.split(/\r?\n/).filter(Boolean);
  const keys = head.split(",").map((k) => k.trim());
  return lines.map((l) => { const c = l.split(","); return Object.fromEntries(keys.map((k, i) => [k, (c[i] ?? "").trim()])); });
}

/** POST /config/discover: configuration discovery over records pasted or read from a file. Needs analyse. */
export function DiscoverRecordsCard() {
  const toast = useToast();
  const may = useCan()("analyse");
  const [text, setText] = useState(SAMPLE);
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sum, setSum] = useState<ConfigDiscoverSummary | null>(null);
  let records: Record<string, unknown>[] = [];
  try { records = parseRecords(text); } catch { records = []; }
  const go = async () => {
    setAsk(false);
    setBusy(true);
    try { const r = await discoverFromRecords(records); setSum(r.summary); toast(t("Discovery finished."), "good"); } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(false); }
  };
  const file = async (f: File | undefined) => { if (f) setText(await f.text()); };
  return (
    <Card title={t("Discover from records")} sub={t("Run configuration discovery over records you paste or upload as CSV or JSON.")}>
      <Field label={t("Records")} hint={t("A JSON array of rows, or CSV with a header row. {n} rows read.", { n: records.length })}>
        <Input value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      <div className="mx-head-actions">
        <input type="file" accept=".csv,.json,text/csv,application/json" title={t("Read the records from a CSV or JSON file")} aria-label={t("Records file")} onChange={(e) => void file(e.target.files?.[0])} />
        <Button variant="secondary" title={may ? t("Run configuration discovery over these records") : t("You need the analyse permission to run discovery")} disabled={!may || busy || records.length === 0} onClick={() => setAsk(true)}>{t("Discover")}</Button>
      </div>
      {sum ? (
        <dl className="mx-tiles">
          <StatTile label={t("SAP version")} value={sum.sap_version} />
          <StatTile label={t("Configuration elements")} value={whole(sum.total_config_elements)} />
          <StatTile label={t("Processes")} value={whole(sum.active_processes)} note={t("{p} partial, {i} inactive", { p: sum.partial_processes, i: sum.inactive_processes })} />
          <StatTile label={t("Findings")} value={whole(sum.total_findings)} note={t("{n} critical", { n: sum.critical_findings })} />
          <StatTile label={t("Configuration health")} value={whole(sum.aggregate_chs)} />
          <StatTile label={t("Estimated impact")} value={money(sum.estimated_total_impact_zar, sum.currency ?? "ZAR")} />
        </dl>
      ) : null}
      <Confirm open={ask} title={t("Run discovery over {n} records?", { n: records.length })} confirmLabel={t("Discover")} cancelLabel={t("Cancel")} onConfirm={() => void go()} onCancel={() => setAsk(false)}>
        <p>{t("This saves a new configuration run that becomes the latest, with its alignment findings and the drift against the previous run.")}</p>
      </Confirm>
    </Card>
  );
}
