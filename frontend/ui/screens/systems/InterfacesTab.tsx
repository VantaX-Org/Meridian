"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getSystemInterfaces, updateSystem, type SapInterface, type SapInterfaceCall, type SystemInterfaces } from "@/lib/api/v2/sys";
import type { InterfacePolicy } from "@/types/api";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { Badge, Button, Card, DataTable, EmptyState, Field, FieldChip, Select, useToast, type Column } from "@/ui/kit";
import { errMsg, Gate, when } from "./shared";

/** SAP's state of an interface, as sap/interface_register.py computes it from SAP's release files. */
const STATE: Record<string, { label: () => string; tone: "go" | "watch" | "stop" }> = {
  released: { label: () => t("Released"), tone: "go" },
  classicAPI: { label: () => t("Classic API"), tone: "go" },
  "documented-rest": { label: () => t("Documented REST API"), tone: "go" },
  noAPI: { label: () => t("Not an API"), tone: "stop" },
  notToBeReleased: { label: () => t("Not to be released"), tone: "stop" },
  customer: { label: () => t("Customer code"), tone: "stop" },
  deprecated: { label: () => t("Deprecated"), tone: "watch" },
  "not-listed": { label: () => t("Not listed by SAP"), tone: "watch" },
  unverified: { label: () => t("Not verified"), tone: "watch" },
  unregistered: { label: () => t("Not in the register"), tone: "stop" },
};
const state = (s: string) => {
  const x = STATE[s];
  return x ? <Badge tone={x.tone}>{x.label()}</Badge> : <Badge tone="neutral">{s}</Badge>;
};

const POLICY: Record<InterfacePolicy, { label: () => string; hint: () => string }> = {
  released: { label: () => t("Released APIs only"), hint: () => t("Calls only what SAP releases or documents as an API. Table readers, ODP over RFC and customer functions are refused before they are sent.") },
  classic: { label: () => t("Classic APIs"), hint: () => t("Also allows SAP functions that are not released APIs, such as the table reader. ODP over RFC and customer functions are refused.") },
  any: { label: () => t("Any interface"), hint: () => t("Calls every interface Meridian uses, and counts each call.") },
};

export function InterfacesTab({ id }: { id: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "system-interfaces", fx, id] as const, queryFn: () => getSystemInterfaces(id), retry: false });
  return (
    <div className="mx-col">
      <Gate q={q} empty={null}>
        {(d) => (
          <>
            <PolicyCard id={id} d={d} />
            <CallsCard d={d} />
            <RegisterCard d={d} />
          </>
        )}
      </Gate>
    </div>
  );
}

function PolicyCard({ id, d }: { id: string; d: SystemInterfaces }) {
  const qc = useQueryClient();
  const toast = useToast();
  const me = useV2Session();
  const [value, setValue] = useState<InterfacePolicy | "">(d.policy_setting ?? "");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await updateSystem(id, { interface_policy: value });
      toast(t("Interface policy saved."), "good");
      await qc.invalidateQueries({ queryKey: ["v2"] });
    } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(false); }
  };
  const options = [
    { value: "", label: t("Deployment default ({policy})", { policy: POLICY[d.deployment_default].label() }) },
    ...(["released", "classic", "any"] as const).map((p) => ({ value: p, label: POLICY[p].label() })),
  ];
  return (
    <Card title={t("Interface policy")} sub={t("Which SAP interfaces Meridian may call on this system. A refused call is never sent, and the run says which interface, its SAP state and SAP's successor.")}>
      <p>
        {t("In force: {policy}", { policy: POLICY[d.policy].label() })}{" "}
        <span className="mx-muted">{d.policy_setting ? t("Set on this system.") : t("The deployment default.")}</span>
      </p>
      <p className="mx-muted">{POLICY[d.policy].hint()}</p>
      {me.can("manage_systems") ? (
        <div className="mx-links">
          <Field label={t("Policy for this system")}>
            <Select value={value} options={options} onChange={(e) => setValue(e.target.value as InterfacePolicy | "")} />
          </Field>
          <Button variant="secondary" disabled={busy || value === (d.policy_setting ?? "")} onClick={() => void save()}>{busy ? t("Saving") : t("Save")}</Button>
        </div>
      ) : null}
    </Card>
  );
}

function CallsCard({ d }: { d: SystemInterfaces }) {
  const run = d.runs[0];
  const cols: Column<SapInterfaceCall>[] = [
    { key: "interface", label: t("Interface"), render: (r) => <FieldChip code={r.interface} />, sort: (r) => r.interface },
    { key: "state", label: t("SAP state"), render: (r) => state(r.state) },
    { key: "calls", label: t("Calls"), align: "end", render: (r) => whole(r.calls), sort: (r) => r.calls },
    { key: "refused", label: t("Refused"), align: "end", render: (r) => whole(r.refused), sort: (r) => r.refused },
    { key: "errors", label: t("Errors"), align: "end", render: (r) => whole(r.errors), sort: (r) => r.errors },
    { key: "user", label: t("Technical user"), render: (r) => (r.technical_user ? <FieldChip code={r.technical_user} /> : t("Not recorded")) },
    { key: "last", label: t("Last call"), render: (r) => when(r.last_at) },
  ];
  return (
    <Card title={t("SAP calls of the last run")} sub={run ? t("{kind} {run}, recorded {at}: {calls} calls, {refused} refused, {errors} errors.", { kind: run.run_kind === "extraction" ? t("Extraction") : run.run_kind, run: run.run_id.slice(0, 8), at: when(run.recorded_at), calls: whole(run.calls), refused: whole(run.refused), errors: whole(run.errors) }) : undefined}>
      {run ? <DataTable columns={cols} rows={run.rows} rowKey={(r) => `${r.interface} ${r.method} ${r.technical_user} ${r.policy}`} label={t("SAP calls per interface")} height={260} />
        : <EmptyState heading={t("No SAP calls recorded yet")} body={t("Every extraction counts its SAP calls per interface. They show here after the next run.")} />}
    </Card>
  );
}

function RegisterCard({ d }: { d: SystemInterfaces }) {
  const cols: Column<SapInterface>[] = [
    { key: "id", label: t("Interface"), render: (r) => <FieldChip code={r.id} description={r.purpose} />, sort: (r) => r.id },
    { key: "state", label: t("SAP state"), render: (r) => state(r.state), sort: (r) => r.state },
    { key: "allowed", label: t("Under this policy"), render: (r) => (r.allowed ? t("Allowed") : t("Refused")), sort: (r) => (r.allowed ? 1 : 0) },
    { key: "next", label: t("Successor or alternative"), render: (r) => (r.successors.length ? r.successors.join(", ") : r.alternative || r.prohibited || t("None named")) },
    { key: "auth", label: t("Authorisation"), render: (r) => r.authorisation || t("Not recorded") },
  ];
  return (
    <Card title={t("Interface register")} sub={t("States from {repo} at {commit} ({licence}).", { repo: d.source.repository, commit: d.source.commit.slice(0, 7), licence: d.source.licence })}>
      {d.interfaces.length ? <DataTable columns={cols} rows={d.interfaces} rowKey={(r) => r.id} label={t("SAP interfaces of this system type")} height={320} />
        : <EmptyState heading={t("No interface registered for this system type")} />}
    </Card>
  );
}
