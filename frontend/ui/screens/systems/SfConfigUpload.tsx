"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { getSfConfigKinds, layoutProblems, uploadSfConfig, type SfConfigProblem } from "@/lib/api/v2/sf-config";
import { errorSentence } from "@/lib/api/v2/client";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import { Button, Card, DataTable, EmptyState, FieldChip, FileDrop, useToast } from "@/ui/kit";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";

const LABEL: Record<string, () => string> = {
  r2h_mapping: () => t("Recruit-to-Hire or Onboarding data mapping"),
  rules: () => t("Business rules"),
  rule_conditions: () => t("Business rule If lines"),
  event_triggers: () => t("Business Configuration rule triggers"),
  position_requisition_mapping: () => t("Position to Requisition mapping"),
};

const problemText = (p: SfConfigProblem): string => [
  ...(p.missing?.length ? [t("Missing columns: {cols}", { cols: p.missing.join(", ") })] : []),
  ...(p.unknown?.length ? [t("Columns not in the layout: {cols}", { cols: p.unknown.join(", ") })] : []),
  ...(p.empty ? [t("The file has no rows.")] : []),
].join(" ");

/** SuccessFactors configuration that no OData set serves: one file per export, checked against its columns and
 * analysed as one run, so a trigger is judged with the rule it runs. */
export function SfConfigUpload({ system }: { system: string }) {
  const toast = useToast();
  const fx = useFixture();
  const me = useV2Session();
  const kinds = useQuery({ queryKey: ["v2", "sf-config-kinds"], queryFn: getSfConfigKinds });
  const [files, setFiles] = useState<Record<string, File>>({});
  const [problems, setProblems] = useState<SfConfigProblem[]>([]);
  const [run, setRun] = useState<string | null>(null);
  const send = useMutation({
    mutationFn: () => uploadSfConfig(system, files),
    onMutate: () => { setProblems([]); setRun(null); },
    onSuccess: (r) => { setRun(r.version_id); toast(t("Configuration uploaded. The checks are running."), "good"); },
    onError: (e) => {
      setProblems(layoutProblems(e));
      toast(errorSentence(e, t("The upload did not work. Nothing was stored.")), "bad");
    },
  });
  const chosen = Object.keys(files).length;
  const canUpload = me.can("upload");
  return (
    <Card title={t("Configuration not reachable by API")} sub={t("SuccessFactors serves these settings in admin screens only. Upload each export to check it with the rules.")}>
      {kinds.isError ? <EmptyState heading={t("The upload kinds could not be read.")} body={t("Try again shortly.")} /> : null}
      {kinds.isPending ? <p className="mx-muted">{t("Loading")}</p> : null}
      {kinds.data ? (
        <div className="mx-col">
          {kinds.data.map((k) => (
            <div key={k.kind}>
              <FileDrop accept=".csv,.xlsx,.xls" label={LABEL[k.kind]?.() ?? k.label}
                status={files[k.kind] ? files[k.kind].name : t("Columns: {cols}", { cols: k.columns.join(", ") })}
                onFile={(f) => setFiles((cur) => {
                  const next = { ...cur };
                  if (f) next[k.kind] = f; else delete next[k.kind];
                  return next;
                })} />
            </div>
          ))}
          <div className="mx-links">
            <Button variant="primary" disabled={!chosen || send.isPending || !canUpload} onClick={() => send.mutate()}
              title={!canUpload ? t("You need the upload permission.") : !chosen ? t("Choose at least one file.") : send.isPending ? t("The upload is running.") : t("Check the columns, then run the rules on these files as one run.")}>
              {send.isPending ? t("Uploading") : t("Upload and check")}
            </Button>
            {run ? <Button variant="ghost" href={withFixture("/runs", fx)}>{t("Open runs")}</Button> : null}
          </div>
          <p className="mx-muted">{t("Column names are matched without regard to case or spacing. A mapping that leaves out a mandatory field gets that field added as unmapped.")}</p>
          {problems.length ? (
            <DataTable label={t("Files refused")} rows={problems} rowKey={(p) => p.kind}
              columns={[
                { key: "k", label: t("Export"), render: (p) => LABEL[p.kind]?.() ?? p.kind },
                { key: "f", label: t("File"), render: (p) => <FieldChip code={p.file} /> },
                { key: "w", label: t("What to fix"), render: problemText },
              ]} />
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}
