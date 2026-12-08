"use client";

/**
 * Design D reports: a library grid by type, the executive pack preview from the first digest, a share link, then the
 * existing build, files, schedules and export sections. Reads /reports/catalogue, /digests, /digests/{id}/preview.json.
 * Gap: no report builder or template endpoint, so "build your own" is the export centre below (dataset, format, run).
 */
import { useState } from "react";
import { buildReport, downloadReportFile } from "@/lib/api/v2/reports";
import { createShareLink } from "@/lib/api/v2/roles";
import { getDigestNumbers, listDigests } from "@/lib/api/v2/step10";
import { useCatalogue, useReportHistory, useSchedules } from "@/lib/v2/admin-queries";
import { useTimeline } from "@/lib/v2/runs-queries";
import { t } from "@/lib/v2/i18n";
import { useRuleText } from "@/lib/v2/sys-queries";
import { BarList, Badge, Button, Card, EmptyState, FieldChip, Input, KpiStrip } from "@/ui/kit";
import { useHref } from "../load/common";
import { useCan } from "./common";
import { roleReason } from "@/lib/permissions";
import { Gate, money, n0, useQ } from "../insights/shared";
import { Reports } from "./Reports";
import { Row, useAct, when } from "./ops/shared";
import "./reports.css";

/** First page of a report as a small SVG: a page with a title bar, text lines and a block, in tokens only. */
function Thumb({ format }: { format: string }) {
  return (
    <svg className="rp-thumb" viewBox="0 0 60 78" role="img" aria-label={t("First page of a {format} report", { format })}>
      <rect x="1" y="1" width="58" height="76" rx="3" fill="var(--mx-surface)" stroke="var(--mx-border-strong)" />
      <rect x="8" y="9" width="30" height="5" rx="1.5" fill="var(--mx-accent)" />
      <rect x="8" y="20" width="44" height="2.5" rx="1" fill="var(--mx-border-strong)" />
      <rect x="8" y="26" width="38" height="2.5" rx="1" fill="var(--mx-border-strong)" />
      <rect x="8" y="36" width="44" height="22" rx="2" fill="var(--mx-accent-soft)" />
      <rect x="8" y="64" width="30" height="2.5" rx="1" fill="var(--mx-border-strong)" />
    </svg>
  );
}

/** Catalogue cards grouped by file format, each built for the latest run. */
export function ReportLibrary() {
  const href = useHref();
  const runs = useTimeline(null, 20);
  const latest = runs.data?.runs.at(-1)?.id;
  const cat = useCatalogue({ version_id: latest });
  const hist = useReportHistory();
  const { run, busy } = useAct("reports");
  const rows = cat.data ?? [];
  const files = hist.data?.items ?? [];
  const formats = [...new Set(rows.map((r) => r.format))];
  const noRun = !runs.isLoading && !latest;
  return (
    <Card title={t("Report library")} sub={t("Every report by type. Build one to add it to Built files.")}>
      <Gate q={cat} empty={rows.length === 0} emptyHeading={t("No reports are available")} emptyBody={t("Reports appear once a run has been scored.")}>
        {noRun ? <EmptyState heading={t("No run has been scored yet")} body={t("A report is built from a run. Start one to build reports.")} action={<Button variant="primary" href={href("/runs")}>{t("Start a run")}</Button>} /> : null}
        {formats.map((f) => (
          <section key={f} className="b8-stack" aria-label={f}>
            <h3 className="mx-muted">{t("{format} reports", { format: f })}</h3>
            <div className="rp-grid">
              {rows.filter((r) => r.format === f).map((r) => {
                const last = files.find((x) => x.kind === r.id);
                return (
                  <Card key={r.id} title={r.name} sub={r.about}>
                    <div className="rp-card">
                      <Thumb format={r.format} />
                      <div className="rp-meta">
                        <div className="mx-chips"><Badge>{r.format}</Badge><Badge>{t("{n} sections", { n: r.sections.length })}</Badge></div>
                        <p className="mx-muted">{r.last_built_at ? t("Last built {when} by {who}", { when: when(r.last_built_at), who: last?.created_by_label ?? t("the schedule") }) : t("Never built")}</p>
                      </div>
                    </div>
                    <Row>
                      <Button variant="secondary" disabled={busy || !r.url} title={busy ? t("Working…") : !r.url ? (r.requires.includes("run") && !latest ? t("Needs a run first") : t("Pick an object or record below")) : t("Build this report")} onClick={() => run(() => buildReport(r), t("Report built."))}>{r.url ? t("Build") : r.requires.includes("run") && !latest ? t("Needs a run first") : t("Pick an object or record below")}</Button>
                      {last ? <Button variant="ghost" disabled={busy} title={busy ? t("Working…") : t("Open the last built file")} onClick={() => run(() => downloadReportFile(last.id, last.file_name).then(() => undefined), t("Report opened."))}>{t("Open last")}</Button> : null}
                    </Row>
                  </Card>
                );
              })}
            </div>
          </section>
        ))}
      </Gate>
    </Card>
  );
}

/** Page KPIs: reports built, the last build, and schedules, each with a link to its list. */
export function ReportKpis() {
  const hist = useReportHistory();
  const sch = useSchedules();
  const files = hist.data?.items ?? [];
  const last = files[0];
  return (
    <KpiStrip label={t("Reports at a glance")} cells={[
      { label: t("Reports built"), value: n0(hist.data?.total ?? files.length), href: "#built-files" },
      { label: t("Last built"), value: last ? when(last.created_at) : t("Never"), note: last ? t("{name} by {who}", { name: last.name, who: last.created_by_label ?? t("the schedule") }) : undefined, href: "#built-files" },
      { label: t("Scheduled"), value: n0((sch.data ?? []).length), href: "#report-schedules" },
    ]} />
  );
}

/** The first digest as numbers: landscape sentence, biggest score moves, value at risk by rule. */
export function ExecutivePack() {
  const text = useRuleText();
  const list = useQ("digests", listDigests);
  const id = list.data?.digests[0]?.id ?? "";
  const num = useQ("digest-numbers", () => getDigestNumbers(id), [id], id !== "");
  const d = num.data;
  const none = !list.isLoading && !id;
  return (
    <Card title={t("Executive pack")} sub={d ? d.name : t("The numbers a digest is built from")}>
      <Gate q={none ? { isLoading: false, isError: false, refetch: () => undefined } : id ? num : list} empty={none || !d}
        emptyHeading={t("No digest is set up")} emptyBody={t("Add a digest under People to see the executive pack here.")}>
        {d ? (
          <div className="b8-stack">
            <p className="b8-narr">{d.landscape.text}</p>
            <h3 className="mx-muted">{t("Score moves")}</h3>
            <BarList label={t("Score moves")} items={d.score_moves.map((m) => ({ id: `${m.system}-${m.module}`, label: `${m.module} ${m.system}`, value: Math.abs(m.delta), display: `${m.before} to ${m.after}`, sev: m.delta < 0 ? "critical" : undefined }))} />
            <h3 className="mx-muted">{t("Value at risk by rule")}</h3>
            <BarList label={t("Value at risk by rule")} items={d.value_at_risk.top.map((v) => ({ id: v.check_id, label: `${v.check_id} ${text(v.check_id)}`, value: v.cost_at_risk, display: `${money(v.cost_at_risk, d.currency)} ${t("on {n} records", { n: n0(v.failing_records) })}` }))} />
            <Row><FieldChip code={d.waves[0]?.id ?? ""} /><span className="mx-muted">{t("{n} approvals waiting, {m} SLA breaches", { n: d.approvals_waiting, m: d.sla_breaches })}</span></Row>
          </div>
        ) : null}
      </Gate>
    </Card>
  );
}

/** Seven day view-only link to this page. */
export function ShareReports() {
  const { run, busy } = useAct("reports");
  const [url, setUrl] = useState("");
  const ok = useCan()("export");
  return (
    <Card title={t("Share")} sub={t("A view-only link to this page that works for 7 days.")}>
      <Row>
        <Button variant="secondary" disabled={busy || !ok} title={!ok ? roleReason("export") : busy ? t("Working…") : t("Create a link to share the reports")} onClick={() => run(async () => { setUrl((await createShareLink("/reports", {}, 7, t("Reports"))).url); }, t("Link created."))}>{t("Create link")}</Button>
        {url ? <Input readOnly aria-label={t("Share link")} value={url} onFocus={(e) => e.currentTarget.select()} /> : null}
      </Row>
    </Card>
  );
}

export function ReportsD() {
  return (
    <Reports lead={<><ReportKpis /><ReportLibrary /><ExecutivePack /><ShareReports /></>} />
  );
}
