"use client";

import { formatInt } from "@/lib/format";
/**
 * The top of Administration: systems, licence, schedule, people and the audit trail on one board. Every figure is read
 * from an existing hook; what no endpoint supplies is left out (see the change report).
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { testSystemConnection } from "@/lib/api/v2/runs";
import { useAudit, useLicence, useRunSchedules, useUpdateStatus, useUsers } from "@/lib/v2/admin-queries";
import { runKeys, useSystemExtractions, useSystemsExtended } from "@/lib/v2/runs-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText, moduleText, roleText } from "@/lib/v2/labels";
import { Blank, Button, Card, DataTable, EmptyState, ErrorState, KpiStrip, Skeleton, useSheet, useToast } from "@/ui/kit";
import { Health, envLabel, errMsg, typeLabel, when } from "../systems/shared";
import { Flow } from "@/ui/screens/flow";
import { day, useCan } from "./common";
import { roleReason } from "@/lib/permissions";
import type { SAPSystemExtended } from "@/types/api";
import "./adminboard.css";

/** Last extract for one system. Two cells read the same query, so it is fetched once. */
function Extract({ id, what }: { id: string; what: "when" | "records" }) {
  const last = useSystemExtractions(id).data?.versions?.[0];
  if (what === "when") return <>{last ? when(last.run_at) : <Blank>{t("Never")}</Blank>}</>;
  return <>{last ? formatInt(Object.values(last.records).reduce((a, b) => a + b, 0)) : <Blank>{t("No run yet")}</Blank>}</>;
}

function SystemActions({ s }: { s: SAPSystemExtended }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const [busy, setBusy] = useState(false);
  const test = async () => {
    setBusy(true);
    try {
      const r = await testSystemConnection(s.id);
      toast(r.connected ? t("{name} answered.", { name: s.name }) : t("{name} did not answer: {why}", { name: s.name, why: r.message }), r.connected ? "good" : "bad");
      await qc.invalidateQueries({ queryKey: runKeys.systems(fx) });
    } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(false); }
  };
  return (
    <span className="ab-row-actions">
      <Button variant="secondary" disabled={busy || !can("manage_systems")} title={!can("manage_systems") ? roleReason("manage_systems") : busy ? t("Working…") : t("Test the connection")} onClick={() => void test()}>{busy ? t("Testing") : t("Test connection")}</Button>
      <Button variant="ghost" href={withFixture(`/s/${s.id}`, fx)}>{t("Edit")}</Button>
      <Button variant="ghost" href={withFixture(`/s/${s.id}`, fx)}>{t("Extract now")}</Button>
    </span>
  );
}

export function AdminBoard() {
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const sheet = useSheet();
  const systems = useSystemsExtended();
  const licence = useLicence();
  const schedules = useRunSchedules();
  const update = useUpdateStatus();
  const users = useUsers({});
  const audit = useAudit({ limit: 5 });
  const list = systems.data ?? [];
  const lic = licence.data;
  const people = users.data?.users ?? [];
  const byRole = Object.entries(people.reduce<Record<string, number>>((m, u) => ({ ...m, [u.role]: (m[u.role] ?? 0) + 1 }), {}));
  const next = (schedules.data?.schedules ?? []).filter((x) => x.active && x.next_run_at).map((x) => x.next_run_at as string).sort()[0];
  const setup = [list.length > 0, !!lic, !!next, people.length > 1];
  return (
    <section className="ab-board" data-testid="admin-board" aria-label={t("Administration board")}>
      <Flow label={t("Admin setup")} at={Math.max(0, setup.findIndex((d) => !d))} steps={[t("Connect a system"), t("Licence"), t("Schedule"), t("People")]}
        states={Object.fromEntries(setup.map((d, i) => [i, d ? "done" : undefined])) as Record<number, "done">} />
      <KpiStrip label={t("Administration at a glance")} cells={[
        { label: t("Systems"), value: systems.isLoading ? null : String(list.length), note: list.length ? t("{n} healthy", { n: list.filter((x) => x.health_status === "healthy").length }) : undefined },
        { label: t("Days left"), value: lic?.days_remaining ?? null, note: lic?.expiry_date ? t("Ends {date}", { date: day(lic.expiry_date) }) : undefined, href: href("/admin/licence") },
        { label: t("Seats used"), value: lic ? String(lic.seats_used ?? 0) : null, note: lic?.seats ? t("of {n}", { n: lic.seats }) : undefined, href: href("/admin/licence") },
        { label: t("Next run"), value: next ? day(next) : null, href: href("/admin/schedules") },
        { label: t("Version"), value: update.data?.current_version ?? null, note: update.data?.update_available ? t("{v} is available", { v: update.data.latest_version }) : undefined, href: href("/admin/system") },
        { label: t("Sign-in accounts"), value: users.isLoading ? null : String(people.length), note: t("{n, plural, one {# role in use} other {# roles in use}}", { n: byRole.length }), href: href("/admin/users") },
      ]} />
      <Card title={t("Systems")} sub={t("{n, plural, one {# system} other {# systems}}", { n: list.length })}
        action={<Button variant="primary" href={href("/s/new")}>{t("Add a system")}</Button>}>
        {systems.isLoading ? <Skeleton lines={3} label={t("Loading the systems")} /> : systems.isError ? <ErrorState request={t("Systems")} onRetry={() => void systems.refetch()} /> : list.length === 0 ? <EmptyState heading={t("No system is connected yet")} body={t("Connect a system to start analysing it.")} action={<Button href={href("/s/new")}>{t("Connect a system")}</Button>} /> : (
          <DataTable<SAPSystemExtended>
            id="admin-systems"
            label={t("Systems")}
            rows={list}
            rowKey={(s) => s.id}
            height={Math.min(420, 44 + list.length * 52)}
            rowHeight={52}
            columns={[
              { key: "name", label: t("System"), width: 240, sort: (s) => s.name, render: (s) => <span className="ab-cell" data-testid="admin-system"><strong>{s.name}</strong><span className="mx-muted">{typeLabel(s.system_type)}, {envLabel(s.environment)}</span></span> },
              { key: "health", label: t("Health"), width: 130, sort: (s) => s.health_status ?? "", render: (s) => <Health value={s.health_status} lastSync={s.last_sync_at ?? null} /> },
              { key: "rel", label: t("Release"), width: 120, render: (s) => s.sap_release || <Blank>{t("Not set")}</Blank> },
              { key: "client", label: t("Client"), width: 90, render: (s) => s.client || <Blank>{t("Not set")}</Blank> },
              { key: "last", label: t("Last extract"), width: 150, render: (s) => <Extract id={s.id} what="when" /> },
              { key: "rec", label: t("Records"), width: 110, align: "end", render: (s) => <Extract id={s.id} what="records" /> },
              { key: "act", label: t("Actions"), width: 330, hideable: false, render: (s) => <SystemActions s={s} /> },
            ]}
          />
        )}
      </Card>
      <div className="ab-grid">
        <Card title={t("Licence")} action={<Button variant="secondary" onClick={() => sheet.open("licence")}>{t("Upload licence file")}</Button>}>
          {licence.isLoading ? <Skeleton lines={3} label={t("Loading the licence")} /> : licence.isError ? <ErrorState request={t("Licence")} onRetry={() => void licence.refetch()} /> : !lic ? <EmptyState heading={t("No licence data")} body={t("Reload the page. If this stays empty, ask your account contact.")} /> : (
            <>
              <p className="ab-sub">{t("Licensed objects")}</p>
              <ul className="ab-chips">{lic.enabled_modules.map((m) => <li key={m}>{moduleText(m)}</li>)}</ul>
            </>
          )}
        </Card>
        <Card title={t("Schedule and version")}>
          <p className="ab-sub">{t("{n, plural, one {# active schedule} other {# active schedules}}", { n: (schedules.data?.schedules ?? []).filter((x) => x.active).length })}</p>
          <div className="ab-actions">
            <Button variant="secondary" href={href("/admin/schedules")}>{t("Change schedule")}</Button>
            <Button variant="secondary" onClick={() => sheet.open("update")}>{t("Update now")}</Button>
          </div>
        </Card>
        <Card title={t("People and roles")}>
          <ul className="ab-chips">{byRole.map(([r, n]) => <li key={r}>{roleText(r)}: {n}</li>)}</ul>
          <div className="ab-actions">
            <Button variant="secondary" href={href("/admin/users")}>{t("Invite a person")}</Button>
            <Button variant="secondary" href={href("/admin/roles")}>{t("Edit roles")}</Button>
          </div>
        </Card>
      </div>
      <Card title={t("Audit trail")} action={<Button variant="ghost" href={href("/admin/audit")}>{t("Open the audit trail")}</Button>}>
        {audit.isLoading ? <Skeleton lines={3} label={t("Loading the audit trail")} /> : audit.isError ? <ErrorState request={t("Audit trail")} onRetry={() => void audit.refetch()} /> : (audit.data?.entries.length ?? 0) === 0 ? <EmptyState heading={t("No audit entries")} body={t("Entries appear here after people make changes.")} /> : (
          <DataTable
            label={t("Audit trail")}
            rows={audit.data?.entries ?? []}
            rowKey={(r) => r.id}
            columns={[
              { key: "w", label: t("When"), render: (r) => day(r.created_at) },
              { key: "a", label: t("Who"), render: (r) => r.actor_email ?? t("System") },
              { key: "x", label: t("Action"), render: (r) => labelText(r.action) },
            ]}
          />
        )}
      </Card>
    </section>
  );
}
