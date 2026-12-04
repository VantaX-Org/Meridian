"use client";

/**
 * Design D reports: a library grid by type, the executive pack preview from the first digest, a share link, then the
 * existing build, files, schedules and export sections. Reads /reports/catalogue, /digests, /digests/{id}/preview.json.
 * Gap: no report builder or template endpoint, so "build your own" is the export centre below (dataset, format, run).
 */
import { useState } from "react";
import { buildReport } from "@/lib/api/v2/reports";
import { createShareLink } from "@/lib/api/v2/roles";
import { getDigestNumbers, listDigests } from "@/lib/api/v2/step10";
import { useCatalogue } from "@/lib/v2/admin-queries";
import { t } from "@/lib/v2/i18n";
import { useRuleText } from "@/lib/v2/sys-queries";
import { BarList, Badge, Button, Card, Code, FieldChip, Input } from "@/ui/kit";
import { Gate, money, n0, useQ } from "../insights/shared";
import { Reports } from "./Reports";
import { Row, useAct } from "./ops/shared";

/** Catalogue cards grouped by file format. */
export function ReportLibrary() {
  const cat = useCatalogue({});
  const { run, busy } = useAct("reports");
  const rows = cat.data ?? [];
  const formats = [...new Set(rows.map((r) => r.format))];
  return (
    <Card title={t("Report library")} sub={t("Every report by type. Build one to add it to Built files.")}>
      <Gate q={cat} empty={rows.length === 0} emptyHeading={t("No reports are available")} emptyBody={t("Reports appear once a run has been scored.")}>
        {formats.map((f) => (
          <section key={f} className="b8-stack" aria-label={f}>
            <h3 className="mx-muted">{t("{format} reports", { format: f })}</h3>
            <div className="mx-grid">
              {rows.filter((r) => r.format === f).map((r) => (
                <Card key={r.id} title={r.name} sub={r.about}>
                  <Row><Code code={r.id} description={r.name} /><Badge>{t("{n} sections", { n: r.sections.length })}</Badge></Row>
                  <Button variant="secondary" disabled={busy || !r.url} onClick={() => run(() => buildReport(r), t("Report built."))}>{r.url ? t("Build") : t("Needs a run first")}</Button>
                </Card>
              ))}
            </div>
          </section>
        ))}
      </Gate>
    </Card>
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
  return (
    <Card title={t("Share")} sub={t("A view-only link to this page that works for 7 days.")}>
      <Row>
        <Button variant="secondary" disabled={busy} onClick={() => run(async () => { setUrl((await createShareLink("/reports", {}, 7, t("Reports"))).url); }, t("Link created."))}>{t("Create link")}</Button>
        {url ? <Input readOnly aria-label={t("Share link")} value={url} onFocus={(e) => e.currentTarget.select()} /> : null}
      </Row>
    </Card>
  );
}

export function ReportsD() {
  return (
    <div className="b8-stack">
      <ReportLibrary />
      <ExecutivePack />
      <ShareReports />
      <Reports />
    </div>
  );
}
