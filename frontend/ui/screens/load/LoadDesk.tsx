"use client";

import { roleReason } from "@/lib/permissions";
import { useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { sortWaves } from "@/lib/v2/waves";
import { formatNumber } from "@/lib/format";
import { useLoadApproval, useDecideLoad, useLoadRuns } from "@/lib/api/next/load";
import { exportDryRunReport, exportLoadFiles, exportReconciliation, getLoadOrder, type LoadFileFormat } from "@/lib/api/v2/migration";
import { acceptHighConfidenceBatch, approveWriteback, getBatches, getBatchPackages, getPendingWritebacks, rejectWriteback } from "@/lib/api/v2/batches";
import { downloadRealignment } from "@/lib/api/config-pairing";
import { Badge, Button, Card, Confirm, DataTable, EmptyState, ExportMenu, Field, Select, Textarea, useToast, WaveList, type Wave } from "@/ui/kit";
import { Gate, humanize, useHref, when } from "./common";
import { useLoadPlan, useWaves } from "./hooks";
import { useCan } from "@/ui/screens/admin/common";

/** Wave status as the load sees it: signed off is loaded, a go verdict is ready, anything else is held. */
export function waveStatus(w: { signed_off_at: string | null; last_verdict?: string | null }): Wave["status"] {
  return w.signed_off_at ? "loaded" : w.last_verdict === "go" ? "ready" : "held";
}

const key = (fx: boolean, ...r: unknown[]) => ["ui", "load", fx, "desk", ...r] as const;

/** The load order by wave: status per wave, what each waits on (from the plan's edges), and the tables each object loads. */
function Order() {
  const fx = useFixture();
  const waves = useWaves();
  const plan = useLoadPlan();
  const order = useQuery({ queryKey: key(fx, "order"), queryFn: () => getLoadOrder() });
  const list = useMemo<Wave[]>(() => {
    const ws = sortWaves(waves.data ?? []);
    const waveOf = new Map<string, string>();
    ws.forEach((w) => w.modules.forEach((m) => waveOf.set(m, w.id)));
    return ws.map((w) => {
      const deps = new Set<string>();
      for (const e of plan.data?.edges ?? []) {
        if (!w.modules.includes(e.after)) continue;
        const b = waveOf.get(e.before);
        if (b && b !== w.id) deps.add(b);
      }
      return { id: w.id, name: w.name, status: waveStatus(w), depends_on: [...deps] };
    });
  }, [waves.data, plan.data]);
  return (
    <Card title={t("Load order by wave")} sub={t("Waves load in this order. A wave waits for the waves it depends on.")}>
      <Gate loading={waves.isLoading} error={waves.isError} retry={() => void waves.refetch()} what={t("the waves")}>
        {list.length ? (
          <WaveList label={t("Load waves")} waves={list} statusLabel={{ loaded: t("Loaded"), ready: t("Ready"), held: t("Held") }} dependsLabel={(n) => t("Waits for {names}", { names: n })} noDeps={t("No dependency known")} />
        ) : <EmptyState heading={t("No wave yet")} body={t("Group objects into a wave to set the order they load in.")} />}
      </Gate>
      {order.data?.objects.length ? (
        <DataTable id="desk-order" label={t("Tables each object loads")} rows={order.data.objects} rowKey={(o) => o.module}
          columns={[
            { key: "o", label: t("Object"), render: (o) => humanize(o.module) },
            { key: "a", label: t("Anchor table"), render: (o) => o.anchor },
            { key: "t", label: t("Tables, in load order"), render: (o) => o.tables.join(", ") },
          ]} />
      ) : null}
    </Card>
  );
}

function RunPick({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const runs = useLoadRuns();
  const items = runs.data ?? [];
  if (!items.length) return null;
  return (
    <Field label={t("Migration run")}>
      <Select value={value} onChange={(e) => onChange(e.target.value)} options={items.map((r) => ({ value: r.id, label: `${r.modules.map(humanize).join(", ")} ${when(r.created_at)}`.trim() }))} />
    </Field>
  );
}

/** The load file: the cleaned records as csv or xlsx, the dry-run report, and the templates it is checked against. */
function LoadFile({ runId }: { runId: string }) {
  const href = useHref();
  if (!runId) return <EmptyState heading={t("No migration run yet")} body={t("Start a run to get a load file.")} />;
  return (
    <div className="mx-actions">
      <ExportMenu label={t("Load file")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "csv", label: t("CSV files in a zip") }]} onExport={(f) => exportLoadFiles(runId, f as LoadFileFormat)} />
      <ExportMenu label={t("Dry-run report")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "pdf", label: t("PDF") }]} onExport={(f) => exportDryRunReport(runId, f as "xlsx" | "pdf")} />
      <Button href={href("/load/templates")}>{t("Open the load templates")}</Button>
    </div>
  );
}

/** The four-eyes load approval of one run and the pending live write-backs. The server refuses the preparer; the refusal is shown as given. */
function Approvals({ runId }: { runId: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const appr = useLoadApproval(runId || null);
  const decide = useDecideLoad(runId);
  const ok = useCan()("approve");
  const wb = useQuery({ queryKey: key(fx, "writebacks"), queryFn: getPendingWritebacks });
  const [ask, setAsk] = useState<"approved" | "rejected" | null>(null);
  const [wbAsk, setWbAsk] = useState<{ id: string; kind: "approve" | "reject" } | null>(null);
  const [reason, setReason] = useState("");
  const done = () => void qc.invalidateQueries({ queryKey: key(fx, "writebacks") });
  const wbDo = useMutation({
    mutationFn: async (v: { id: string; kind: "approve" | "reject"; reason: string }) => { if (v.kind === "approve") await approveWriteback(v.id); else await rejectWriteback(v.id, v.reason); },
    onSuccess: (_r, v) => { toast(v.kind === "approve" ? t("Write-back approved") : t("Write-back rejected"), "good"); setWbAsk(null); setReason(""); done(); },
    onError: (e) => { toast(errorSentence(e, t("The decision could not be saved")), "bad"); setWbAsk(null); },
  });
  const a = appr.data;
  const state = a?.rejected ? t("Rejected") : a?.second ? t("Approved") : a?.first?.at ? t("Waiting for a second person") : t("Not prepared");
  const send = (d: "approved" | "rejected") => decide.mutate({ decision: d }, {
    onSuccess: () => toast(d === "approved" ? t("Load approved") : t("Load rejected"), "good"),
    onError: (e) => toast(errorSentence(e, t("The decision could not be saved")), "bad"),
    onSettled: () => setAsk(null),
  });
  return (
    <Card title={t("Approvals")} sub={t("Two people decide. The person who prepared a load cannot approve it.")}>
      {runId ? (
        <Gate loading={appr.isLoading} error={appr.isError} retry={() => void appr.refetch()} what={t("the load approval")}>
          <p className="mx-actions">
            <Badge tone={a?.second ? "good" : a?.rejected ? "bad" : "watch"}>{state}</Badge>
            {a?.preparer.name ? <span className="mx-muted">{t("Prepared by {name}", { name: a.preparer.name })}</span> : null}
            {a?.second?.name ? <span className="mx-muted">{t("Approved by {name}", { name: a.second.name })}</span> : null}
          </p>
          {a?.first?.at && !a.second && !a.rejected ? (
            <div className="mx-actions">
              <Button variant="primary" disabled={!ok} title={ok ? undefined : roleReason("approve")} onClick={() => setAsk("approved")}>{t("Approve the load")}</Button>
              <Button disabled={!ok} title={ok ? undefined : roleReason("approve")} onClick={() => setAsk("rejected")}>{t("Reject the load")}</Button>
            </div>
          ) : null}
        </Gate>
      ) : <EmptyState heading={t("No migration run yet")} body={t("Start a run to approve its load.")} />}
      <Gate loading={wb.isLoading} error={wb.isError} retry={() => void wb.refetch()} what={t("the pending write-backs")}>
        {wb.data?.approvals.length ? (
          <DataTable id="desk-writebacks" label={t("Write-backs waiting for a second person")} rows={wb.data.approvals} rowKey={(r) => r.id}
            columns={[
              { key: "m", label: t("Object"), render: (r) => (r.module ? humanize(r.module) : "") },
              { key: "r", label: t("Rule"), render: (r) => [r.check_id, r.rule_message].filter(Boolean).join(" ") },
              { key: "n", label: t("Records"), align: "end", render: (r) => r.records_updated },
              { key: "by", label: t("Requested by"), render: (r) => r.requested_by_name ?? "" },
              { key: "act", label: t("Decision"), render: (r) => (
                <span className="mx-actions">
                  <Button disabled={!ok} title={ok ? undefined : roleReason("approve")} onClick={() => setWbAsk({ id: r.id, kind: "approve" })}>{t("Approve")}</Button>
                  <Button disabled={!ok} title={ok ? undefined : roleReason("approve")} onClick={() => setWbAsk({ id: r.id, kind: "reject" })}>{t("Reject")}</Button>
                </span>
              ) },
            ]} />
        ) : <p className="mx-muted">{t("No write-back is waiting for approval.")}</p>}
        {wb.data && !wb.data.live_enabled ? <p className="mx-muted">{t("Live write-back to SAP is off on this deployment. Deliver the fixes with the export.")}</p> : null}
      </Gate>
      <Confirm open={ask !== null} title={ask === "approved" ? t("Approve this load?") : t("Reject this load?")} confirmLabel={ask === "approved" ? t("Approve") : t("Reject")} cancelLabel={t("Cancel")} danger={ask === "rejected"} onCancel={() => setAsk(null)} onConfirm={() => ask && send(ask)}>
        <p>{t("Your decision is recorded with your name.")}</p>
      </Confirm>
      <Confirm open={wbAsk !== null} title={wbAsk?.kind === "approve" ? t("Release this write to SAP?") : t("Reject this write-back?")} confirmLabel={wbAsk?.kind === "approve" ? t("Approve") : t("Reject")} cancelLabel={t("Cancel")} danger={wbAsk?.kind === "reject"} onCancel={() => { setWbAsk(null); setReason(""); }} onConfirm={() => wbAsk && (wbAsk.kind === "approve" || reason.trim()) && wbDo.mutate({ ...wbAsk, reason })}>
        {wbAsk?.kind === "reject" ? <Field label={t("Reason")}><Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} /></Field> : <p>{t("The write goes to SAP at once. Four eyes: you are not the requester.")}</p>}
      </Confirm>
    </Card>
  );
}

/** Remediation batches: the files made from each, and accept high confidence (four eyes: never the batch's creator). */
function Batches() {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const href = useHref();
  const q = useQuery({ queryKey: key(fx, "batches"), queryFn: getBatches });
  const [pick, setPick] = useState<string | null>(null);
  const [ask, setAsk] = useState<string | null>(null);
  const ok = useCan()("approve");
  const pk = useQuery({ queryKey: key(fx, "packages", pick), queryFn: () => getBatchPackages(pick as string), enabled: !!pick });
  const acc = useMutation({
    mutationFn: (id: string) => acceptHighConfidenceBatch(id),
    onSuccess: (r) => { toast(t("{n} fixes accepted", { n: r.accepted }), "good"); void qc.invalidateQueries({ queryKey: key(fx, "batches") }); },
    onError: (e) => toast(errorSentence(e, t("The fixes could not be accepted")), "bad"),
    onSettled: () => setAsk(null),
  });
  const rows = q.data?.items ?? [];
  return (
    <Card title={t("Remediation batches")} sub={t("Fixes grouped for one hand-over. Accepting high-confidence fixes needs a second person.")}>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the batches")}>
        {rows.length ? (
          <DataTable id="desk-batches" label={t("Remediation batches")} rows={rows} rowKey={(b) => b.id}
            columns={[
              { key: "n", label: t("Batch"), render: (b) => <Link href={href(`/approvals?batch=${encodeURIComponent(b.id)}`)}>{b.name}</Link> },
              { key: "s", label: t("Status"), render: (b) => <Badge tone={b.status === "exported" ? "good" : b.status === "draft" ? "neutral" : "info"}>{humanize(b.status)}</Badge> },
              { key: "i", label: t("Fixes"), align: "end", sort: (b) => b.items, render: (b) => b.items },
              { key: "a", label: t("High confidence"), align: "end", sort: (b) => b.auto_approvable, render: (b) => b.auto_approvable },
              { key: "by", label: t("Created by"), render: (b) => b.created_by_label ?? "" },
              { key: "act", label: t("Actions"), render: (b) => (
                <span className="mx-actions">
                  <Button onClick={() => setPick(b.id)}>{t("Load files")}</Button>
                  {b.status === "draft" && b.auto_approvable > 0 ? <Button disabled={!ok} title={ok ? undefined : roleReason("approve")} onClick={() => setAsk(b.id)}>{t("Accept high confidence")}</Button> : null}
                </span>
              ) },
            ]} />
        ) : <EmptyState heading={t("No batch yet")} body={t("Group fixes into a batch to hand them over.")} />}
      </Gate>
      {pick ? (
        <Gate loading={pk.isLoading} error={pk.isError} retry={() => void pk.refetch()} what={t("the load files")}>
          {pk.data?.items.length ? (
            <DataTable id="desk-packages" label={t("Load files of the batch")} rows={pk.data.items} rowKey={(p) => p.id}
              columns={[
                { key: "f", label: t("File"), render: (p) => p.filename },
                { key: "fmt", label: t("Format"), render: (p) => humanize(p.format) },
                { key: "n", label: t("Fixes"), align: "end", render: (p) => p.item_count },
                { key: "sz", label: t("Size"), align: "end", render: (p) => t("{n} KB", { n: formatNumber(Math.max(1, Math.round(p.size_bytes / 1024))) }) },
                { key: "by", label: t("Approved by"), render: (p) => p.approved_by_label ?? "" },
                { key: "at", label: t("Date"), render: (p) => when(p.created_at) },
              ]} />
          ) : <p className="mx-muted">{t("No load file has been made from this batch yet.")}</p>}
        </Gate>
      ) : null}
      <Confirm open={ask !== null} title={t("Accept every high-confidence fix?")} confirmLabel={t("Accept")} cancelLabel={t("Cancel")} onCancel={() => setAsk(null)} onConfirm={() => ask && acc.mutate(ask)}>
        <p>{t("The person who created the batch cannot do this. The server refuses them.")}</p>
      </Confirm>
    </Card>
  );
}

/** What the load hands back: the config realignment and the post-load reconciliation of one run. */
function Downloads({ runId }: { runId: string }) {
  if (!runId) return null;
  return (
    <Card title={t("Downloads")} sub={t("Reports for the selected run.")}>
      <div className="mx-actions">
        <ExportMenu label={t("Config realignment")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "pdf", label: t("PDF") }]} onExport={(f) => downloadRealignment(runId, f as "xlsx" | "pdf")} />
        <ExportMenu label={t("Post-load reconciliation")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => exportReconciliation(runId)} />
      </div>
    </Card>
  );
}

/** The Load desk: order by wave, the load file, approvals, remediation batches and downloads, on the Load home. */
export function LoadDesk() {
  useInterfaceLang();
  const runs = useLoadRuns();
  const [sel, setSel] = useState("");
  const runId = sel || runs.data?.[0]?.id || "";
  return (
    <>
      <Order />
      <Card title={t("Load file")} sub={t("The cleaned records in the format the new system loads.")}>
        <RunPick value={runId} onChange={setSel} />
        <LoadFile runId={runId} />
      </Card>
      <Approvals runId={runId} />
      <Batches />
      <Downloads runId={runId} />
    </>
  );
}
