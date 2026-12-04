"use client";

import { useState } from "react";
import { exportAudit } from "@/lib/api/v2/admin";
import { useAudit, useAuditActors, useAuditVerify } from "@/lib/v2/admin-queries";
import { t } from "@/lib/v2/i18n";
import { Button, ExportMenu, Card, Code, DataTable, Field, Input, Select, EmptyState, ErrorState, Skeleton, StatTile } from "@/ui/kit";
import { Row, Sec, when } from "./shared";

const PAGE = 50;

export function Audit() {
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [entity, setEntity] = useState("");
  const [offset, setOffset] = useState(0);
  const params = { actor_user_id: actor || undefined, action: action || undefined, entity_type: entity || undefined, limit: PAGE, offset };
  const q = useAudit(params);
  const actors = useAuditActors();
  const verify = useAuditVerify();
  const rows = q.data?.entries ?? [];
  const total = q.data?.total ?? 0;
  return (
    <Sec title={t("Audit log")} scope="audit" q={[q]} context={t("{n} entries", { n: total })}
      facts={[t("{n} audit entries match the filter.", { n: total })]}
      actions={<ExportMenu personalData formats={[{ id: "csv", label: t("CSV") }, { id: "xlsx", label: t("Excel workbook") }]} onExport={async (f) => { await exportAudit(f as "csv" | "xlsx", params); }} />}>
      <Card title={t("Tamper check")} sub={t("Each audit entry is chained to the one before it. The check walks the chain and reports the first break.")}
        action={<Button variant="secondary" disabled={verify.isFetching} onClick={() => void verify.refetch()}>{t("Check again")}</Button>}>
        {verify.isError ? <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void verify.refetch()} />
          : !verify.data ? <Skeleton lines={2} label={t("Loading {screen}", { screen: t("Tamper check") })} />
          : (
            <>
              <dl className="mx-tiles">
                <StatTile label={t("Chain")} value={verify.data.ok ? t("Intact") : t("Broken")} note={verify.data.ok ? undefined : t("The chain breaks. See the first breaks below.")} />
                <StatTile label={t("Entries checked")} value={verify.data.rows_checked} />
                <StatTile label={t("Payloads erased")} value={verify.data.payloads_erased} />
              </dl>
              {verify.data.errors.length > 0 && (
                <ul className="mx-col">{verify.data.errors.map((e) => <li key={e}>{e}</li>)}</ul>
              )}
            </>
          )}
      </Card>
      <Row>
        <Field label={t("Actor")}>
          <Select value={actor} onChange={(e) => { setActor(e.target.value); setOffset(0); }}
            options={[{ value: "", label: t("Everyone") }, ...(actors.data?.actors ?? []).map((a) => ({ value: a.id, label: a.name }))]} />
        </Field>
        <Field label={t("Action")}><Input value={action} onChange={(e) => { setAction(e.target.value); setOffset(0); }} /></Field>
        <Field label={t("Entity type")}><Input value={entity} onChange={(e) => { setEntity(e.target.value); setOffset(0); }} /></Field>
      </Row>
      <Card title={t("Entries")} sub={t("{from} to {to} of {total}", { from: total ? offset + 1 : 0, to: Math.min(offset + PAGE, total), total })}>
        {rows.length === 0 ? <EmptyState heading={t("No audit entries match.")} body={t("Change the filter or the dates to see more entries.")} /> : (
          <DataTable label={t("Audit entries")} rows={rows} rowKey={(r) => r.id} height={420}
            columns={[
              { key: "created_at", label: t("When"), render: (r) => when(r.created_at), sort: (r) => r.created_at },
              { key: "actor", label: t("Actor"), render: (r) => r.actor_email ?? t("System") },
              { key: "action", label: t("Action"), render: (r) => <Code code={r.action} description={`${r.method} ${r.path}`} /> },
              { key: "entity", label: t("Entity"), render: (r) => r.entity_type ? <Code code={r.entity_type} description={r.entity_id ?? ""} /> : "" },
              { key: "status", label: t("Status"), align: "end", render: (r) => r.status_code },
            ]} />
        )}
        <Row>
          <Button variant="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("Previous")}</Button>
          <Button variant="ghost" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>{t("Next")}</Button>
        </Row>
      </Card>
    </Sec>
  );
}
