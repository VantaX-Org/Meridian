"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { startObjects, usePortfolio } from "@/lib/api/next/portfolio";
import { t } from "@/lib/v2/i18n";
import { useLandscape } from "@/lib/v2/queries";
import { DASH } from "@/lib/v2/score";
import { BarList, Button, Card, DataTable, EmptyState, ExportMenu, Stepper, useToast, type Column } from "@/ui/kit";
import { BOARD_COLS, colLabel, colOf, statusOf, type BoardCol } from "@/ui/screens/home/FlowBoard";
import { objectPath as rowPath } from "@/ui/screens/home/links";
import { objectPath } from "@/ui/screens/object-tabs/TabFrame";
import { compactCount, score as fmt } from "./format";
import { sevLabel } from "./RuleGrid";
import type { ObjectData } from "./useObjectData";
import type { ObjectRun } from "./useObjectRun";

type Row = ObjectData["failing"][number];

const statusText = (n: number | null): string => {
  const s = statusOf(n);
  return s === "ready" ? t("Ready, 85 or more") : s === "held" ? t("Held under 85") : t("Not scored yet");
};
const TONE = { ready: "go", held: "watch", none: "none" } as const;

/** Where the object's next step lives. Pull has no page: it starts a pull. */
const nextHref = (c: BoardCol, obj: string): string | null =>
  c === "pull" ? null : c === "export" ? `${obj}/clean?step=export` : c === "fix" ? `${obj}/clean` : c === "import" ? `${obj}/clean?step=import` : c === "score" ? `${obj}/runs` : "/load";

/**
 * The Flowboard object header: big DQS against the 70 and 85 gates, where the object is on the six-step board,
 * one Continue action, failing rules by severity, and the fields that hold the object back.
 */
export function FlowObject({ o, d, system, module, href }: { o: ObjectRun; d: ObjectData; system: string; module: string; href: (p: string) => string }) {
  const pf = usePortfolio({}, true);
  const land = useLandscape(null);
  const toast = useToast();
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const obj = objectPath(system, module);
  const row = pf.data?.objects.find((r) => rowPath(r, land.data?.systems ?? []) === obj) ?? null;
  const col = row ? colOf(row) : null;
  const st = statusOf(d.now);
  const proposed = new Map(d.groups.map((g) => [g.check_id, g.proposed]));
  const target = col ? nextHref(col, obj) : null;

  const pull = async () => {
    setBusy(true);
    try { await startObjects([o.module]); toast(t("{object} queued for a new pull.", { object: o.label }), "good"); void qc.invalidateQueries({ queryKey: ["next", "portfolio"] }); }
    catch { toast(t("The pull could not be started."), "bad"); } finally { setBusy(false); }
  };

  const sev = d.bySev.filter((s) => s.sev === "critical" || s.sev === "high" || s.sev === "medium");
  const columns: Column<Row>[] = [
    { key: "field", label: t("Field"), render: (r) => <><code className="mx-code">{r.field || DASH}</code> <span className="mx-muted">{r.field_description ?? ""}</span></> },
    { key: "check_id", label: t("Rule"), render: (r) => <><code className="mx-code">{r.check_id}</code> <span>{r.name}</span></> },
    { key: "country", label: t("Country"), render: () => DASH },
    { key: "affected_count", label: t("Records"), align: "end", render: (r) => compactCount(r.affected_count) },
    { key: "fix", label: t("Fix"), render: (r) => ((proposed.get(r.check_id) ?? 0) > 0 ? <span className="mx-home-pill" data-tone="go">{t("Auto-clean")}</span> : <span className="mx-home-pill">{t("Excel")}</span>) },
  ];

  return (
    <section className="mx-fbo" aria-label={t("Object at a glance")} data-testid="flow-object">
      <div className="mx-fbo-head">
        <div className="mx-fbo-score">
          <span className="mx-fb-dqs mx-fbo-dqs" data-tone={TONE[st]}>{d.now === null ? DASH : fmt(d.now)}</span>
          <span className="mx-fb-unit">{t("DQS, gates at 70 and 85")}</span>
          <span className="mx-home-pill" data-tone={TONE[st]}>{statusText(d.now)}</span>
        </div>
        {col ? (
          col === "pull" ? <Button variant="primary" disabled={busy} onClick={() => void pull()}>{t("Continue: {step}", { step: colLabel(col) })}</Button>
            : target ? <Button variant="primary" href={href(target)}>{t("Continue: {step}", { step: colLabel(col) })}</Button> : null
        ) : null}
      </div>
      {col ? <Stepper label={t("Clean cycle board")} size="compact" current={BOARD_COLS.indexOf(col)} steps={BOARD_COLS.map((c) => ({ id: c, label: colLabel(c) }))} /> : null}
      <div className="mx-board-row">
        <Card title={t("DQS by country")}>
          <EmptyState heading={t("No score per country yet")} body={t("Meridian does not yet score each country on its own for this object.")} />
        </Card>
        <Card title={t("Failing rules by severity")}>
          {sev.some((s) => s.rules > 0)
            ? <BarList label={t("Failing rules by severity")} items={sev.map((s) => ({ id: s.sev, sev: s.sev, label: sevLabel(s.sev), value: s.rules, display: t("{n} rules, {m} records", { n: s.rules, m: compactCount(s.records) }) }))} />
            : <p className="mx-muted">{t("Every measured rule passes.")}</p>}
        </Card>
      </div>
      <Card title={t("Fields holding this object back")} action={<ExportMenu label={t("Export to Excel")} disabled={!d.download} summary={t("The cleaning workbook for this object in this run, every failing record with its fix columns.")}
        formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => (d.download ? d.download() : Promise.reject(new Error(t("No run yet"))))} />}>
        {d.failing.length
          ? <DataTable label={t("Fields holding this object back")} columns={columns} rows={d.failing} rowKey={(r) => r.check_id} height={320} />
          : <EmptyState heading={t("Nothing holds this object back")} body={t("Every measured rule passes.")} />}
      </Card>
    </section>
  );
}
