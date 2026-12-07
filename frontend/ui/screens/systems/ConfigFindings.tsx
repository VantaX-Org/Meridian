"use client";

import { useConfigFindings } from "@/lib/v2/sys-queries";
import type { AlignmentFinding } from "@/lib/api/v2/config";
import { t } from "@/lib/v2/i18n";
import { money, whole } from "@/lib/v2/format";
import { Card, DataTable, EmptyState, SeverityPill } from "@/ui/kit";
import { sevLabel } from "@/ui/screens/rules/format";
import { Gate } from "./shared";

type Kind = "alignment" | "ghost" | "shadow";
const TITLE: Record<Kind, () => string> = {
  alignment: () => t("Configuration alignment"),
  ghost: () => t("Ghost configuration"),
  shadow: () => t("Shadow configuration"),
};
const SUB: Record<Kind, () => string> = {
  alignment: () => t("Where the configuration and the way the system is used disagree."),
  ghost: () => t("Configured but never used in the data."),
  shadow: () => t("Run in the data but not configured."),
};
const NONE: Record<Kind, () => string> = {
  alignment: () => t("No alignment findings in the latest run."),
  ghost: () => t("No unused configuration in the latest run."),
  shadow: () => t("No unconfigured process in the latest run."),
};
const SHOWN = 4;

/** Alignment findings, ghost settings or shadow processes of the latest config run of one system, code beside text. */
export function ConfigFindingsCard({ kind, system }: { kind: Kind; system: string }) {
  const q = useConfigFindings(kind, system);
  return (
    <Card title={TITLE[kind]()} sub={SUB[kind]()}>
      <Gate q={q} empty={{ heading: t("No configuration run yet"), body: t("Discover the configuration first.") }}>
        {(d) => d.findings.length === 0 ? <EmptyState heading={NONE[kind]()} body={t("Nothing to act on here.")} /> : (
          <DataTable<AlignmentFinding>
            label={TITLE[kind]()}
            rowKey={(r) => r.check_id}
            rows={d.findings}
            height={280}
            columns={[
              { key: "check", label: t("Finding"), render: (r) => (
                // Check ids such as SHADOW-RTR are not TABLE-FIELD pairs, so FieldChip's field formatting would misprint them.
                <span className="mx-fieldchip"><code className="mx-code">{r.check_id}</code><span title={r.title}>{r.title}</span></span>
              ) },
              { key: "module", label: t("Module"), render: (r) => r.module },
              { key: "severity", label: t("Severity"), render: (r) => <SeverityPill sev={r.severity} label={sevLabel(r.severity)} /> },
              { key: "affected", label: t("Affected"), render: (r) => <span title={r.affected_elements.join(", ")}>{r.affected_elements.slice(0, SHOWN).join(", ")}{r.affected_elements.length > SHOWN ? ` ${t("and {n} more", { n: whole(r.affected_elements.length - SHOWN) })}` : ""}</span> },
              { key: "remediation", label: t("Fix"), render: (r) => r.remediation || r.description },
              { key: "impact", label: t("Estimated impact"), align: "end", render: (r) => money(r.estimated_impact_zar, d.currency ?? "ZAR") },
            ]}
          />
        )}
      </Gate>
    </Card>
  );
}
