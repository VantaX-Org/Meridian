"use client";

import { useState } from "react";
import { exportAudit } from "@/lib/api/v2/admin";
import { useAiAudit, useAudit, useAuditActors, useAuditVerify } from "@/lib/v2/admin-queries";
import { labelText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import type { AuditEntry } from "@/lib/api/audit";
import { Button, ExportMenu, Card, Code, CodeView, DataTable, Field, Input, Select, EmptyState, ErrorState, KpiStrip, Skeleton, TabPanel, Tabs } from "@/ui/kit";
import { Row, Sec, when } from "./shared";

const PAGE = 50;

export function Audit() {
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [entity, setEntity] = useState("");
  const [entityId, setEntityId] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [offset, setOffset] = useState(0);
  const [tab, setTab] = useState("trail");
  const [open, setOpen] = useState<AuditEntry | null>(null);
  const params = {
    actor_user_id: actor || undefined, action: action || undefined, entity_type: entity || undefined, entity_id: entityId || undefined,
    since: since ? `${since}T00:00:00Z` : undefined, until: until ? `${until}T23:59:59Z` : undefined, limit: PAGE, offset,
  };
  const q = useAudit(params);
  const actors = useAuditActors();
  const verify = useAuditVerify();
  const rows = q.data?.entries ?? [];
  const total = q.data?.total ?? 0;
  return (
    <Sec title={t("Audit log")} scope="audit" q={[q]} context={t("{n} entries", { n: total })}
      facts={[t("{n} audit entries match the filter.", { n: total })]}
      actions={<ExportMenu personalData formats={[{ id: "csv", label: t("CSV") }, { id: "xlsx", label: t("Excel workbook") }]} onExport={async (f) => { await exportAudit(f as "csv" | "xlsx", params); }} />}>
      <Tabs idBase="audit" label={t("Audit views")} value={tab} onChange={setTab}
        items={[{ id: "trail", label: t("Audit trail") }, { id: "llm", label: t("LLM calls") }]} />
      <TabPanel idBase="audit" value={tab} className="mx-col">
      {tab === "llm" ? <LlmCalls /> : (<>
      <Card title={t("Tamper check")} sub={t("Each audit entry is chained to the one before it. The check walks the chain and reports the first break.")}
        action={<Button variant="secondary" disabled={verify.isFetching} title={verify.isFetching ? t("Checking…") : undefined} onClick={() => void verify.refetch()}>{t("Check again")}</Button>}>
        {verify.isError ? <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void verify.refetch()} />
          : !verify.data ? <Skeleton lines={2} label={t("Loading {screen}", { screen: t("Tamper check") })} />
          : (
            <>
              <p className="mx-verify" data-tone={verify.data.ok ? "go" : "stop"} role="status">
                <strong>{verify.data.ok ? t("Chain intact") : t("Chain broken")}</strong>{" "}
                {t("Last verified {when}.", { when: when(new Date(verify.dataUpdatedAt).toISOString()) })}
                {verify.data.ok ? "" : ` ${t("The chain breaks. See the first breaks below.")}`}
              </p>
              <KpiStrip label={t("Audit chain")} cells={[
                { label: t("Entries checked"), value: verify.data.rows_checked, note: t("Entries {first} to {last}", { first: verify.data.first_seq ?? 0, last: verify.data.last_seq ?? 0 }) },
                { label: t("Payloads erased"), value: verify.data.payloads_erased },
                { label: t("Entries in the filter"), value: total },
              ]} />
              {verify.data.errors.length > 0 && (
                <ul className="mx-col">{verify.data.errors.map((e) => <li key={e}>{e}</li>)}</ul>
              )}
            </>
          )}
      </Card>
      <Card title={t("Entries")} sub={t("{from} to {to} of {total}", { from: total ? offset + 1 : 0, to: Math.min(offset + PAGE, total), total })}>
        <Row>
          <Field label={t("Actor")}>
            <Select value={actor} onChange={(e) => { setActor(e.target.value); setOffset(0); }}
              options={[{ value: "", label: t("Everyone") }, ...(actors.data?.actors ?? []).map((a) => ({ value: a.id, label: a.name }))]} />
          </Field>
          <Field label={t("Action")}><Input value={action} onChange={(e) => { setAction(e.target.value); setOffset(0); }} /></Field>
          <Field label={t("Entity type")}><Input value={entity} onChange={(e) => { setEntity(e.target.value); setOffset(0); }} /></Field>
          <Field label={t("Entity id")}><Input value={entityId} onChange={(e) => { setEntityId(e.target.value.trim()); setOffset(0); }} /></Field>
          <Field label={t("From")}><Input type="date" value={since} onChange={(e) => { setSince(e.target.value); setOffset(0); }} /></Field>
          <Field label={t("To")}><Input type="date" value={until} onChange={(e) => { setUntil(e.target.value); setOffset(0); }} /></Field>
        </Row>
        {rows.length === 0 ? <EmptyState heading={t("No audit entries match.")} body={t("Change the filter or the dates to see more entries.")} /> : (
          <DataTable label={t("Audit entries")} rows={rows} rowKey={(r) => r.id} height={420} selected={open?.id ?? null} onSelect={(r) => setOpen(open?.id === r.id ? null : r)}
            columns={[
              { key: "created_at", label: t("When"), render: (r) => when(r.created_at), sort: (r) => r.created_at },
              { key: "actor", label: t("Actor"), render: (r) => r.actor_email ?? t("System") },
              { key: "action", label: t("Action"), render: (r) => <Code code={r.action} description={`${r.method} ${r.path}`} /> },
              { key: "entity", label: t("Entity"), render: (r) => r.entity_type ? <><Code code={r.entity_type} description={labelText(r.entity_type)} />{r.entity_id ? <span className="mx-muted mx-num"> {r.entity_id}</span> : null}</> : "" },
              { key: "status", label: t("Status"), align: "end", render: (r) => r.status_code },
            ]} />
        )}
        <Row>
          <Button variant="ghost" disabled={offset === 0} title={offset === 0 ? t("This is the first page.") : undefined} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("Previous")}</Button>
          <Button variant="ghost" disabled={offset + PAGE >= total} title={offset + PAGE >= total ? t("This is the last page.") : undefined} onClick={() => setOffset(offset + PAGE)}>{t("Next")}</Button>
        </Row>
      </Card>
      {open ? <AuditChange entry={open} onClose={() => setOpen(null)} /> : null}
      </>)}
      </TabPanel>
    </Sec>
  );
}

const json = (v: unknown) => (v === null || v === undefined ? "" : JSON.stringify(v, null, 2));

/** One audit entry opened: who did what, when, and the value before and after. */
export function AuditChange({ entry: r, onClose }: { entry: AuditEntry; onClose: () => void }) {
  return (
    <Card title={t("Change detail")} sub={`${r.actor_email ?? t("System")}, ${when(r.created_at)}`}
      action={<Button variant="ghost" onClick={onClose}>{t("Close")}</Button>}>
      <p><Code code={r.action} description={`${r.method} ${r.path}`} />{r.entity_id ? <span className="mx-muted mx-num"> {r.entity_id}</span> : null}</p>
      <Row>
        <div className="mx-col"><strong>{t("Before")}</strong>{r.before_json == null ? <span className="mx-muted">{t("No value recorded")}</span> : <CodeView label={t("Before")} text={json(r.before_json)} />}</div>
        <div className="mx-col"><strong>{t("After")}</strong>{r.after_json == null ? <span className="mx-muted">{t("No value recorded")}</span> : <CodeView label={t("After")} text={json(r.after_json)} />}</div>
      </Row>
    </Card>
  );
}

/** Every LLM call the agents made (GET /audit/llm): which service, model, tokens and latency, and how often a deterministic rule answered first. */
function LlmCalls() {
  const [offset, setOffset] = useState(0);
  const q = useAiAudit({ limit: PAGE, offset });
  if (q.isLoading) return <Skeleton lines={6} label={t("Loading {screen}", { screen: t("LLM calls") })} />;
  if (q.isError || !q.data) return <ErrorState request={t("LLM calls")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const { entries, total, cache } = q.data;
  return (
    <>
      <Card title={t("LLM calls")} sub={t("{from} to {to} of {total}", { from: total ? offset + 1 : 0, to: Math.min(offset + PAGE, total), total })}>
        {entries.length === 0 ? <EmptyState heading={t("No LLM calls are logged.")} body={t("Calls appear here once an agent asks the language model for help.")} /> : (
          <DataTable label={t("LLM calls")} rows={entries} rowKey={(r) => r.id} height={420}
            columns={[
              { key: "called_at", label: t("When"), render: (r) => when(r.called_at), sort: (r) => r.called_at },
              { key: "service", label: t("Service"), render: (r) => <Code code={r.service_name} description={labelText(r.service_name)} /> },
              { key: "model", label: t("Model"), render: (r) => r.model_version ?? "" },
              { key: "tokens", label: t("Tokens"), align: "end", render: (r) => r.token_count ?? "" },
              { key: "latency", label: t("Latency ms"), align: "end", render: (r) => r.latency_ms ?? "" },
              { key: "result", label: t("Result"), render: (r) => r.success ? t("Answered") : <Code code={t("Failed")} description={r.skip_reason ?? ""} /> },
              { key: "deterministic", label: t("Rule answered first"), render: (r) => r.deterministic_hit ? t("Yes") : t("No") },
            ]} />
        )}
        <Row>
          <Button variant="ghost" disabled={offset === 0} title={offset === 0 ? t("This is the first page.") : undefined} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("Previous")}</Button>
          <Button variant="ghost" disabled={offset + PAGE >= total} title={offset + PAGE >= total ? t("This is the last page.") : undefined} onClick={() => setOffset(offset + PAGE)}>{t("Next")}</Button>
        </Row>
      </Card>
      {cache.length > 0 && (
        <Card title={t("Decisions by service")} sub={t("How many decisions each service made, and how many a deterministic rule settled without the model.")}>
          <DataTable label={t("Decisions by service")} rows={cache} rowKey={(r) => r.service_name} height={240}
            columns={[
              { key: "service", label: t("Service"), render: (r) => <Code code={r.service_name} description={labelText(r.service_name)} /> },
              { key: "decisions", label: t("Decisions"), align: "end", render: (r) => r.decisions },
              { key: "deterministic", label: t("Settled by a rule"), align: "end", render: (r) => r.deterministic },
            ]} />
        </Card>
      )}
    </>
  );
}
