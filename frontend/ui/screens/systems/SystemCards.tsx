"use client";

import { useState } from "react";
import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { writeClipboard } from "@/lib/browser";
import { healthCheck, syncConfig } from "@/lib/api/v2/connectivity";
import { syncSystem, type SyncRun } from "@/lib/api/v2/admin";
import { setMigrationTarget } from "@/lib/api/v2/sys";
import { testSystemConnection } from "@/lib/api/v2/runs";
import { useSyncRuns } from "@/lib/v2/admin-queries";
import { runKeys, useSystemModules } from "@/lib/v2/runs-queries";
import { moduleText } from "@/lib/v2/labels";
import { whole } from "@/lib/v2/format";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import type { SAPSystemExtended } from "@/types/api";
import { ActionMenu, Badge, Button, DataTable, EmptyState, EnvBadge, FieldChip, Sheet, Toggle, useToast, type Column } from "@/ui/kit";
import { Gate, Health, envLabel, errMsg, typeLabel, when } from "./shared";
import { ProductionWrites } from "./ProductionWrites";

interface Result { ok: boolean; message: string }

/** One system as a card: where it lives, whether it answers, and the few things you do to it. Details open the module table. */
function SystemCard({ s, onRemove }: { s: SAPSystemExtended; onRemove: (s: SAPSystemExtended) => void }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const me = useV2Session();
  const manage = me.can("manage_systems");
  const run = me.can("trigger_sync") || manage;
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [open, setOpen] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: runKeys.systems(fx) });

  const test = async () => {
    setBusy("test");
    try {
      const r = await testSystemConnection(s.id);
      setResult({ ok: r.connected, message: r.message });
      await refresh();
    } catch (e) { setResult({ ok: false, message: errMsg(e) }); } finally { setBusy(null); }
  };
  const pair = async (on: boolean) => {
    setBusy("pair");
    try {
      await setMigrationTarget(s.id, on);
      toast(on ? t("{name} is now the target of a paired move.", { name: s.name }) : t("{name} is no longer a paired target.", { name: s.name }), "good");
      await refresh();
    } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(null); }
  };
  const sync = async () => {
    setBusy("sync");
    try {
      const r = await syncSystem(s.id);
      toast(r.profile_count ? t("{n} schedules of {name} started.", { n: r.profile_count, name: s.name }) : t("{name} has no active schedule to run.", { name: s.name }), r.profile_count ? "good" : "info");
      await qc.invalidateQueries({ queryKey: ["v2"] });
    } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(null); }
  };

  return (
    <article className="mx-syscard" aria-label={s.name}>
      <header>
        <h2><Link href={withFixture(`/s/${s.id}`, fx)}>{s.name}</Link></h2>
        <EnvBadge environment={s.environment} title={envLabel(s.environment)} />
        <Health value={s.health_status} lastSync={s.last_sync_at ?? null} />
      </header>
      <dl>
        <div><dt>{t("Type")}</dt><dd>{typeLabel(s.system_type)}</dd></div>
        <div><dt>{t("Host")}</dt><dd>{s.host ?? s.base_url ? <span className="sy-host"><code className="mx-code" title={(s.host ?? s.base_url) as string}>{s.host ?? s.base_url}</code><Button variant="ghost" aria-label={t("Copy host")} onClick={() => void writeClipboard((s.host ?? s.base_url) as string)}>{t("Copy")}</Button></span> : t("Not set")}</dd></div>
        <div><dt>{t("Client")}</dt><dd>{s.client ?? t("Not set")}</dd></div>
        <div><dt>{t("Role")}</dt><dd>{s.migration_target ? t("Paired target") : s.role === "target" ? t("Target") : t("Source")}</dd></div>
        <div><dt>{t("Last sync")}</dt><dd>{when(s.last_sync_at)}</dd></div>
      </dl>
      {result ? <p role="status" className={result.ok ? undefined : "mx-error"}>{result.ok ? t("{name} answered.", { name: s.name }) : t("{name} did not answer: {why}", { name: s.name, why: result.message })}</p> : null}
      {s.health_message && !result && s.health_status !== "healthy" ? <p className="mx-muted">{s.health_message}</p> : null}
      {manage ? <div className="mx-col"><Toggle label={t("Target of a paired move")} checked={!!s.migration_target} disabled={busy !== null} title={busy !== null ? t("Wait for the last action to finish.") : undefined} onChange={(on) => void pair(on)} /><p className="mx-muted">{t("Turn this on when the system receives the data of a paired move. Runs then compare source and target.")}</p></div> : null}
      <ProductionWrites s={s} />
      <footer>
        {run ? <Button variant="secondary" disabled={busy !== null} title={busy !== null ? t("Wait for the last action to finish.") : undefined} onClick={() => void sync()}>{busy === "sync" ? t("Starting") : t("Sync now")}</Button> : null}
        <ActionMenu label={t("More actions")} items={[
          { id: "test", label: busy === "test" ? t("Testing") : t("Test connection"), disabled: busy !== null, title: busy !== null ? t("Wait for the last action to finish.") : undefined, onClick: () => void test() },
          { id: "mods", label: t("Modules and runs"), onClick: () => setOpen(true) },
          ...(manage ? [{ id: "del", label: t("Delete"), danger: true, onClick: () => onRemove(s) }] : []),
        ]} />
      </footer>
      {open ? <SystemSheet s={s} onClose={() => setOpen(false)} /> : null}
    </article>
  );
}

const runState = (s: string): string => (s === "completed" || s === "success" ? t("Completed") : s === "failed" ? t("Failed") : s === "running" ? t("Running") : s);

/** The module table, the system's own checks, and its recent scheduled runs. Mounted only while open, so nothing is read before. */
function SystemSheet({ s, onClose }: { s: SAPSystemExtended; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const run = useV2Session().can("trigger_sync");
  const mods = useSystemModules(s.id);
  const runs = useSyncRuns(s.id);
  const [busy, setBusy] = useState<string | null>(null);
  const act = async (key: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(key);
    try { await fn(); toast(done, "good"); await qc.invalidateQueries({ queryKey: ["v2"] }); } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(null); }
  };
  const enabled = (mods.data ?? []).filter((m) => m.enabled).map((m) => m.module);

  const modCols: Column<NonNullable<typeof mods.data>[number]>[] = [
    { key: "m", label: t("Module"), sort: (m) => m.module, render: (m) => <FieldChip code={m.module} description={moduleText(m.module)} /> },
    { key: "on", label: t("Enabled"), render: (m) => <Badge tone={m.enabled ? "go" : "neutral"}>{m.enabled ? t("Enabled") : t("Off")}</Badge> },
    { key: "last", label: t("Last sync"), sort: (m) => m.last_synced_at ?? "", render: (m) => when(m.last_synced_at) },
    { key: "rows", label: t("Rows"), align: "end", sort: (m) => m.row_count, render: (m) => <span className="mx-num">{whole(m.row_count)}</span> },
  ];
  const runCols: Column<SyncRun>[] = [
    { key: "at", label: t("Started"), sort: (r) => r.started_at, render: (r) => when(r.started_at) },
    { key: "st", label: t("Status"), render: (r) => runState(r.status) },
    { key: "rows", label: t("Rows"), align: "end", sort: (r) => r.rows_extracted, render: (r) => <span className="mx-num">{whole(r.rows_extracted)}</span> },
    { key: "err", label: t("Detail"), render: (r) => r.error_detail ?? "" },
  ];

  return (
    <Sheet open onClose={onClose} label={t("{name}: modules and runs", { name: s.name })} closeLabel={t("Close")}>
      <h2>{s.name}</h2>
      {run ? (
        <p className="mx-links">
          <Button variant="secondary" disabled={busy !== null} title={busy !== null ? t("Wait for the last action to finish.") : undefined} onClick={() => void act("hc", () => healthCheck(s.id), t("Health check queued."))}>{busy === "hc" ? t("Starting") : t("Run health check")}</Button>
          <Button variant="secondary" disabled={busy !== null || enabled.length === 0} title={busy !== null ? t("Wait for the last action to finish.") : enabled.length === 0 ? t("No module is switched on.") : undefined} onClick={() => void act("cs", () => syncConfig(s.id, enabled), t("Configuration sync queued."))}>{busy === "cs" ? t("Starting") : t("Sync configuration")}</Button>
        </p>
      ) : null}
      <h3>{t("Modules")}</h3>
      <Gate q={mods} empty={{ heading: t("Modules are not available"), body: t("This system type has no module list.") }}>
        {(d) => d.length === 0
          ? <EmptyState heading={t("No module is enabled")} body={t("Enable a module in the system settings to read it.")} />
          : <DataTable columns={modCols} rows={d} rowKey={(m) => m.module} label={t("Modules of {name}", { name: s.name })} height={280} />}
      </Gate>
      <h3>{t("Recent scheduled runs")}</h3>
      <Gate q={runs} empty={{ heading: t("Runs are not available") }}>
        {(d) => d.length === 0
          ? <EmptyState heading={t("No scheduled run yet")} body={t("A run appears here once a schedule fires or you press Sync now.")} />
          : <DataTable columns={runCols} rows={d} rowKey={(r) => r.id} label={t("Scheduled runs of {name}", { name: s.name })} height={280} />}
      </Gate>
    </Sheet>
  );
}

export function SystemCards({ systems, onRemove }: { systems: SAPSystemExtended[]; onRemove: (s: SAPSystemExtended) => void }) {
  return <div className="mx-syscards">{systems.map((s) => <SystemCard key={s.id} s={s} onRemove={onRemove} />)}</div>;
}
