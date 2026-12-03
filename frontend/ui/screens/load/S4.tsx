"use client";

import { useState } from "react";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import type { S4Area } from "@/lib/api/v2/s4";
import { Card, DataTable, EmptyState, FieldChip, MasterList, PageHeader, Sheet, StatTile, useAletheiaScope, useStacked, type Severity, Badge } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { Gate, humanize, pct, useBack } from "./common";
import { useS4 } from "./hooks";
import { useCrumbs, Flow, LOAD_STEPS } from "@/ui/screens/flow";

const sevOf = (s: string): Severity => (s === "red" ? "critical" : s === "amber" ? "medium" : s === "green" ? "low" : "info");
const statusLabel = (s: string): string => (s === "red" ? t("Failing") : s === "amber" ? t("Warning") : s === "green" ? t("Passing") : t("Not evaluated"));

/** Rules that must pass before the move to S/4, grouped by the simplification area they come from. */
export function S4() {
  useInterfaceLang();
  const back = useBack();
  const q = useS4();
  const stacked = useStacked();
  const [sel, setSel] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const d = q.data;
  const areas = d?.areas ?? [];
  const cur: S4Area | null = areas.find((a) => a.area === sel) ?? (stacked ? null : areas[0] ?? null);
  const max = Math.max(1, ...areas.map((a) => a.failing_records));

  useAletheiaScope({
    key: "load/s4",
    label: t("Asking about S/4 readiness"),
    suggestions: [t("Which area blocks the move?")],
    answer: () => {
      const bad = areas.filter((a) => a.blocking_failing > 0);
      return bad.length
        ? { text: t("{n} areas have blocking rules that fail.", { n: bad.length }), evidence: bad.slice(0, 5).map((a) => `${a.area} ${a.label}`) }
        : { text: t("No area has a blocking rule that fails."), evidence: [] };
    },
  });

  const detail = cur ? (
    <Card title={`${cur.area} ${cur.label}`} sub={cur.simplification_item ?? undefined}>
      <dl className="mx-tiles">
        <StatTile label={t("Rules")} value={cur.rules} note={t("Readiness rules in this area")} />
        <StatTile label={t("Evaluated")} value={cur.evaluated} note={t("of {n} rules", { n: cur.rules })} />
        <StatTile label={t("Failing records")} value={cur.failing_records} note={t("Records failing at least one rule")} />
        <StatTile label={t("Blocking")} value={cur.blocking_failing} note={t("Blocking rules that fail")} />
      </dl>
      {cur.checks.length ? (
        <DataTable
          label={t("Checks")}
          rows={cur.checks}
          rowKey={(c) => c.check_id}
          columns={[
            { key: "id", label: t("Rule"), sort: (c) => c.check_id, render: (c) => <FieldChip code={c.check_id} description={c.name || humanize(c.module ?? "")} /> },
            { key: "i", label: t("Impact"), render: (c) => (c.impact === "blocking" ? t("Blocking") : t("Warning")) },
            { key: "s", label: t("Status"), render: (c) => <Badge tone={statusOf(c.status).tone}>{statusLabel(c.status)}</Badge> },
            { key: "a", label: t("Records affected"), align: "end", sort: (c) => c.affected_count, render: (c) => c.affected_count },
            { key: "p", label: t("Pass rate"), align: "end", sort: (c) => c.pass_rate ?? -1, render: (c) => pct(c.pass_rate) },
          ]}
        />
      ) : <EmptyState heading={t("No check in this area")} body={t("Choose another area to see its checks.")} />}
    </Card>
  ) : <EmptyState heading={t("Choose an area")} body={t("Its checks appear here.")} />;

  const crumbs = useCrumbs();
  return (
    <>
      <PageHeader crumbs={crumbs("load", t("S/4 readiness"))} stepper={<Flow label={t("Load journey")} at={3} steps={LOAD_STEPS()} />} back={back} title={t("S/4 readiness")} context={t("Rules that must pass before the move to S/4HANA.")} />
      <dl className="mx-tiles">
        <StatTile label={t("Rules")} value={d?.rules ?? 0} note={t("Readiness rules in every area")} />
        <StatTile label={t("Evaluated")} value={d?.evaluated ?? 0} note={t("of {n} rules", { n: d?.rules ?? 0 })} />
        <StatTile label={t("Failing records")} value={d?.failing_records ?? 0} note={t("Records failing at least one rule")} />
        <StatTile label={t("Blocking rules failing")} value={d?.blocking_failing ?? 0} note={t("Each one stops the move")} />
        <StatTile label={t("Assessment")} value={d?.ready ? t("Ready") : d?.assessment === "not_assessed" ? t("Not assessed") : t("Not ready")} note={t("Ready when no blocking rule fails")} />
      </dl>
      <div className="mx-split">
        <div className="mx-col">
          <Card title={t("Areas")}>
            <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("S/4 readiness")}>
              {areas.length ? (
                <MasterList
                  label={t("Areas")}
                  selectedId={cur?.area ?? null}
                  onSelect={(id) => { setSel(id); setOpen(true); }}
                  rows={areas.map((a) => ({ id: a.area, severity: sevOf(a.status), severityLabel: statusLabel(a.status), code: a.area, text: a.simplification_item ? `${a.label} (${a.simplification_item})` : a.label, countLabel: String(a.failing_records), ratio: a.failing_records / max }))}
                />
              ) : <EmptyState heading={t("No S/4 rule evaluated yet")} body={t("Run an analysis to evaluate the rules.")} />}
            </Gate>
          </Card>
        </div>
        {stacked ? <Sheet open={open && cur !== null} onClose={() => setOpen(false)} label={t("Area detail")} closeLabel={t("Close")}>{detail}</Sheet> : <div className="mx-col">{detail}</div>}
      </div>
    </>
  );
}
