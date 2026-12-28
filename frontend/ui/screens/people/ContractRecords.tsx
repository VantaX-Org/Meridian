"use client";

import "@/ui/screens/rules/w5.css";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { listContracts } from "@/lib/api/v2/roles";
import { errorSentence } from "@/lib/api/v2/client";
import { getRecordSummary, listRecordViolations, resolveRecords, type RecordViolation } from "@/lib/api/v2/record-contracts";
import { roleReason, useCan } from "@/lib/permissions";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { describeField } from "@/lib/v2/sap-fields";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Skeleton, StatTile, Textarea, useSheet, useToast } from "@/ui/kit";

const is404 = (e: unknown) => (e as { response?: { status?: number } } | null)?.response?.status === 404;

/** Who changed the record and how, in one sentence; a change SAP made with no change document says so. */
export function changedBy(v: Pick<RecordViolation, "changed_by" | "changed_tcode" | "changed_at">): string {
  return v.changed_by ? t("Changed by {user} with {tcode} on {date}", { user: v.changed_by, tcode: v.changed_tcode ?? t("an unknown transaction"), date: v.changed_at ? formatDate(v.changed_at, "date") : t("an unknown date") }) : t("Changed in SAP, no change document");
}

/** Records a delta extraction found changed so that they break a contract rule: what, who changed it, and a way to waive with a reason. */
export function ContractRecords({ id, module = "material_master" }: { id: string; module?: string }) {
  const fx = useFixture();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const [keys, setKeys] = useState<string[]>([]);
  const [ask, setAsk] = useState(false);
  const [note, setNote] = useState("");
  const sum = useQuery({ queryKey: ["contract-records", fx, id, "summary"], queryFn: () => getRecordSummary(id), retry: false });
  const list = useQuery({ queryKey: ["contract-records", fx, id, "list"], queryFn: () => listRecordViolations(id, { limit: 200 }), retry: false });
  const waive = useMutation({
    mutationFn: () => resolveRecords(id, keys, "waive", note.trim()),
    onSuccess: (r) => { setAsk(false); setKeys([]); setNote(""); void qc.invalidateQueries({ queryKey: ["contract-records"] }); toast(t("{n} records waived", { n: r.updated }), "good"); },
    onError: (e) => toast(errorSentence(e, t("The records could not be waived.")), "bad"),
  });
  if (is404(sum.error) || is404(list.error)) return null;
  if (sum.isLoading || list.isLoading) return <Skeleton lines={5} label={t("Loading changed records")} />;
  if (sum.isError || list.isError || !sum.data || !list.data) return <ErrorState heading={t("The changed records could not be loaded")} retryLabel={t("Try again")} onRetry={() => { void sum.refetch(); void list.refetch(); }} />;
  const s = sum.data;
  const rows = list.data.items;
  const allowed = can("approve");
  const notChecked = s.not_compared.length ? <p className="mx-muted">{t("Not checked: {tables}", { tables: s.not_compared.join(", ") })}</p> : null;
  return (
    <Card title={t("Rules for each changed record")} sub={t("Each delta extraction is checked against these rules.")}>
      {rows.length === 0 && s.open === 0 ? (
        <><EmptyState heading={t("No changed record breaks this contract")} body={t("Each delta extraction is checked against these rules.")} />{notChecked}</>
      ) : (
        <div className="mx-col">
          <dl className="mx-tiles">
            <StatTile label={t("Open")} value={s.open} note={t("Changed records that break a rule")} />
            <StatTile label={t("New in the last extraction")} value={s.last_run?.new_violations ?? 0} note={t("First seen in the newest delta")} />
            <StatTile label={t("Resolved")} value={s.last_run?.resolved ?? 0} note={t("No longer breaking a rule")} />
          </dl>
          {notChecked}
          <DataTable<RecordViolation> label={t("Changed records")} rows={rows} rowKey={(v) => v.id} selection="multi" selectedKeys={keys} onSelectedKeys={setKeys}
            bulkBar={(ks) => ks.length ? <Button variant="secondary" disabled={!allowed} title={allowed ? undefined : roleReason("approve")} onClick={() => setAsk(true)}>{t("Waive")}</Button> : null}
            columns={[
              { key: "k", label: t("Record"), render: (v) => <span className="w5-mono">{v.record_key}</span> },
              { key: "c", label: t("Rule"), render: (v) => <span className="mx-col"><span>{v.clause_reading}</span>{v.field ? <FieldChip code={`${v.table_name}.${v.field}`} description={describeField(`${v.table_name}.${v.field}`) ?? undefined} /> : null}</span> },
              { key: "w", label: t("What changed"), render: (v) => <span className="mx-col"><span>{changedBy(v)}</span>{v.status === "waived" ? <span className="mx-muted">{t("Waived")}</span> : null}</span> },
              { key: "f", label: t("First seen"), render: (v) => (v.first_version ? <span className="w5-mono">{v.first_version.slice(0, 8)}</span> : "") },
              { key: "o", label: t("Open record"), render: (v) => <Button variant="ghost" onClick={() => sheet.open("record", { module, recordKey: v.record_key })}>{t("Open record")}</Button> },
            ]} />
        </div>
      )}
      <Confirm open={ask} title={t("Waive {n} records", { n: keys.length })} confirmLabel={t("Waive")} cancelLabel={t("Cancel")} onCancel={() => setAsk(false)} onConfirm={() => { if (note.trim()) waive.mutate(); }}>
        <Field label={t("Reason")} hint={t("A waive needs a reason. It is kept with the record.")}><Textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {note.trim() ? null : <p className="mx-muted" role="status">{t("Write a reason to continue.")}</p>}
      </Confirm>
    </Card>
  );
}

/** The open record breaches of one contract as a number, for a table cell. Nothing when there are none or the server has no record contracts. */
export function RecordBreachCount({ id }: { id: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["contract-records", fx, id, "summary"], queryFn: () => getRecordSummary(id), retry: false });
  return q.data && q.data.open > 0 ? <span>{t("{n} changed records", { n: q.data.open })}</span> : null;
}

/** Extract screen: how many changed records break a contract, linking to the contracts. Hidden at zero or when the server has no record contracts. */
export function ChangedRecordsLine() {
  const fx = useFixture();
  const q = useQuery({
    queryKey: ["contract-records", fx, "all"], retry: false,
    queryFn: async () => {
      const list = await listContracts();
      const open = await Promise.all(list.contracts.slice(0, 50).map((c) => getRecordSummary(c.id).then((s) => s.open).catch(() => 0)));
      return open.reduce((a, b) => a + b, 0);
    },
  });
  if (!q.data) return null;
  return <p role="status">{t("{n} changed records break a contract", { n: q.data })} <Button variant="ghost" href={withFixture("/people/contracts", fx)}>{t("Open the contracts")}</Button></p>;
}
