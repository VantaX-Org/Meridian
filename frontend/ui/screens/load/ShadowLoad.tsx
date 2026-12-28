"use client";

/**
 * The load prediction of one run: which records the target would refuse and why, then, once the mock has run, how that compared.
 * The prediction reads dictionaries and configuration only. Nothing here is sent to SAP.
 */
import { useState } from "react";
import Link from "next/link";
import { formatInt, formatPct } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { describeField, describeTable } from "@/lib/v2/sap-fields";
import { getShadowRecords, type Basis, type Shadow, type ShadowGroup } from "@/lib/api/v2/shadow-load";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { Badge, Card, DataTable, EmptyState, FieldChip, Sheet, StatTile } from "@/ui/kit";
import { objectPath } from "@/ui/screens/object-tabs/TabFrame";
import { Gate, humanize, useHref } from "./common";
import { unitText } from "./forecastText";
import { useShadow, useShadowGroups } from "./hooks";
import { ShadowAfter } from "./ShadowAfter";
import "./w4.css";

export const basisLabel = (b: Basis | string): string => (b === "live" ? t("Live configuration") : b === "learned" ? t("Learned") : t("Standard baseline"));
const ratio = (n: number | null | undefined): string => (n === null || n === undefined ? t("n/a") : formatPct(n * 100));

/** SAP message class and number exactly as learned from a log; never typed in. */
export const MessageCode = ({ m }: { m: { class: string; number: string; text: string | null } | null }) =>
  m ? <span><code className="w4-mono">{m.class} {m.number}</code> {m.text ?? ""}</span> : <span className="mx-muted">{t("Not learned yet")}</span>;

function Records({ runId, group }: { runId: string; group: ShadowGroup }) {
  const fx = useFixture();
  const href = useHref();
  const q = useQuery({ queryKey: ["ui", "load", fx, "shadow-records", runId, group.predictor, group.target_field], queryFn: () => getShadowRecords(runId, { predictor: group.predictor, target_field: group.target_field ?? undefined, limit: 100 }) });
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the records")}>
      {q.data?.items.length ? (
        <DataTable label={t("Records predicted to fail")} rows={q.data.items} rowKey={(r) => `${r.target_table}|${r.record_key}`} columns={[
          { key: "k", label: t("Record"), render: (r) => <Link href={href(objectPath("_", group.module, `records/${encodeURIComponent(r.record_key)}`))}><code className="w4-mono">{r.record_key}</code></Link> },
          { key: "t", label: t("Target table"), render: (r) => <FieldChip code={r.target_table} description={describeTable(r.target_table) ?? undefined} /> },
          { key: "f", label: t("Field"), render: (r) => (r.target_field ? <FieldChip code={r.target_field} description={describeField(`${r.target_table}.${r.target_field}`) ?? undefined} /> : "") },
          { key: "o", label: t("Organisational unit"), render: (r) => (r.org_unit ? unitText(r.org_unit) : "") },
        ]} />
      ) : <EmptyState heading={t("No records to list")} body={t("The records of this cause are not stored for this run.")} />}
    </Gate>
  );
}

function Predicted({ runId, s }: { runId: string; s: Shadow }) {
  const q = useShadowGroups(runId, true);
  const [open, setOpen] = useState<ShadowGroup | null>(null);
  const items = q.data?.items ?? [];
  return (
    <Card title={t("Predicted errors")} sub={t("What the target would refuse, in words, before any load")}>
      {s.config_basis === "baseline" ? <p className="w4-notice" role="note">{t("The target system is not connected. These predictions use the SAP standard and are provisional.")}</p> : null}
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the predicted errors")}>
        {items.length ? (
          <DataTable<ShadowGroup> label={t("Predicted errors")} rows={items} rowKey={(g) => `${g.predictor}|${g.target_table}|${g.target_field}|${g.org_unit}`} onSelect={setOpen} columns={[
            { key: "c", label: t("Cause"), render: (g) => g.words },
            { key: "f", label: t("Field"), render: (g) => (g.target_field ? <FieldChip code={`${g.target_table}-${g.target_field}`} description={g.field_text ?? undefined} /> : <FieldChip code={g.target_table} />) },
            { key: "o", label: t("Organisational unit"), render: (g) => (g.org_unit ? unitText(g.org_unit) : "") },
            { key: "r", label: t("Records"), align: "end", sort: (g) => g.records, render: (g) => formatInt(g.records) },
            { key: "m", label: t("Expected message"), render: (g) => <MessageCode m={g.expected_message} /> },
            { key: "p", label: t("Measured precision"), align: "end", sort: (g) => g.measured_precision ?? -1, render: (g) => ratio(g.measured_precision) },
            { key: "b", label: t("Basis"), render: (g) => <Badge tone={g.provisional ? "watch" : "info"}>{g.provisional ? `${basisLabel(g.basis)}, ${t("provisional")}` : basisLabel(g.basis)}</Badge> },
          ]} />
        ) : (
          <EmptyState heading={t("No record is predicted to fail.")} body={t("{n} records were judged on the {basis}. An empty list on the standard baseline is not proof.", { n: formatInt(s.records), basis: basisLabel(s.config_basis === "mixed" ? "baseline" : s.config_basis).toLowerCase() })} />
        )}
      </Gate>
      <Sheet open={!!open} onClose={() => setOpen(null)} label={t("Records predicted to fail")} closeLabel={t("Close")}>
        {open ? <div className="mx-col"><h2 className="mx-card-t">{open.words}</h2><Records runId={runId} group={open} /></div> : null}
      </Sheet>
    </Card>
  );
}

const reasonText = (r: string): string => (r === "table_not_read" ? t("Its table could not be read.") : humanize(r));

function NotEvaluated({ list }: { list: Shadow["not_evaluated"] }) {
  if (!list.length) return null;
  return (
    <Card title={t("Not evaluated")} sub={t("{n, plural, one {# check could not run} other {# checks could not run}}", { n: list.length })}>
      <details>
        <summary>{t("Show what could not be checked")}</summary>
        <ul className="lb-list">
          {list.map((x) => (
            <li key={`${x.predictor}|${x.table}`}><FieldChip code={x.predictor} /> {x.table ? <FieldChip code={x.table} /> : null} <span className="mx-muted">{reasonText(x.reason)} {t("Connect the target system and sync its configuration.")}</span></li>
          ))}
        </ul>
      </details>
    </Card>
  );
}

/** The shadow load of one run, at the top of the Load simulation tab. */
export function ShadowLoad({ runId }: { runId: string }) {
  const q = useShadow(runId);
  const s = q.data;
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the load prediction")}>
      {s === null ? (
        <EmptyState heading={t("This run has no load prediction. Run the analysis again to get one.")} body={t("Runs made before the load prediction existed, or with it switched off, have none.")} />
      ) : s ? (
        <div className="mx-col">
          <dl className="mx-tiles">
            <StatTile label={t("Records judged")} value={formatInt(s.records)} note={basisLabel(s.config_basis === "mixed" ? "baseline" : s.config_basis)} />
            <StatTile label={t("Predicted to fail")} value={formatInt(s.predicted_fail)} note={t("Counted against readiness")} />
            <StatTile label={t("Provisional")} value={formatInt(s.predicted_provisional)} note={t("Not counted until measured")} />
            <StatTile label={t("Match rate")} value={s.match ? ratio(s.match.match_rate) : t("Not compared yet")} note={s.match ? (s.match.successes === "inferred" ? t("Inferred from the error log") : t("Measured against the target")) : undefined} />
          </dl>
          <Predicted runId={runId} s={s} />
          <NotEvaluated list={s.not_evaluated} />
          <ShadowAfter runId={runId} match={s.match} />
        </div>
      ) : null}
    </Gate>
  );
}
