"use client";

/** POST /master-records/{id}/writeback: a read-only check of what a write-back would do, for apply-permission holders.
 *  Nothing is written: the write-back itself is simulated, approved by a second person and applied by the worker. */
import { useState } from "react";
import { checkWriteback, type WritebackPreview, type WritebackTarget } from "@/lib/api/v2/golden-writeback";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Button, Card, DataTable, EmptyState, FieldChip } from "@/ui/kit";

const methodText = (m: WritebackTarget["method"]) => (m === "rfc_bapi" ? t("BAPI call") : m === "odata_patch" ? t("OData update") : t("None"));

export function WritebackCheck({ id }: { id: string }) {
  const may = useCan()("apply");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<WritebackPreview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setErr(null);
    try { setRes(await checkWriteback(id)); }
    catch (e) { setErr((e as { response?: { data?: { detail?: string } } }).response?.data?.detail ?? t("The check could not run. Nothing was changed.")); }
    finally { setBusy(false); }
  };
  return (
    <Card title={t("Write-back check")} sub={t("Read only. Shows what a write-back would send to each system; nothing is written to SAP.")}
      action={<Button variant="secondary" disabled={busy || !may} title={may ? t("Check this golden record against every target system without writing") : roleReason("apply")} onClick={run}>{t("Check write-back")}</Button>}>
      {err ? <EmptyState heading={t("Not checked")} body={err} />
        : !res ? <EmptyState heading={t("Not checked yet")} body={t("Run the check to see each target system and the fields it can take.")} />
        : (
          <div className="mx-col">
            <dl className="mx-kv">
              <dt>{t("Object key")}</dt><dd>{res.sap_object_key}</dd>
              <dt>{t("Any field writable")}</dt><dd>{res.writeback_supported ? t("Yes") : t("No")}</dd>
              <dt>{t("Live write-back")}</dt><dd>{res.live_enabled ? t("Switched on") : t("Switched off")}</dd>
              {res.message ? <><dt>{t("Note")}</dt><dd>{res.message}</dd></> : null}
              {res.unresolved_sources.length ? <><dt>{t("Sources not found")}</dt><dd>{res.unresolved_sources.join(", ")}</dd></> : null}
            </dl>
            <DataTable<WritebackTarget> label={t("Write-back targets")} rows={res.targets} rowKey={(x) => x.system_id} height={200}
              columns={[
                { key: "sys", label: t("System"), render: (x) => <FieldChip code={x.system_type} description={x.system_name ?? x.system_id} /> },
                { key: "how", label: t("Method"), render: (x) => x.bapi ? <FieldChip code={x.bapi} description={methodText(x.method)} /> : methodText(x.method) },
                { key: "ok", label: t("Supported"), render: (x) => x.supported ? t("Yes") : x.reason ?? t("No") },
                { key: "n", label: t("Writable fields"), align: "end", render: (x) => t("{n} of {total}", { n: x.fields.filter((f) => f.supported).length, total: x.fields.length }) },
              ]} />
          </div>
        )}
    </Card>
  );
}
