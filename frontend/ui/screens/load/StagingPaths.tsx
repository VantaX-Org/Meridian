"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { t } from "@/lib/v2/i18n";
import { roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import {
  getStagingDatabase, getStagingPaths, removeStagingDatabase, saveStagingDatabase,
  type StagingDatabase, type StagingPath, type StagingPathInfo, type StagingPaths,
} from "@/lib/api/v2/migration";
import { Badge, Button, Confirm, Field, FieldChip, Input, Toggle, useToast } from "@/ui/kit";
import { Gate } from "./common";
import "./staging.css";

/** The three ways the run's records reach the Migration Cockpit's staging tables (api/routes/staging_load.py PATHS). */
export const pathName = (p: StagingPath): string =>
  p === "cockpit_file" ? t("The Cockpit's own template file") : p === "hana_sql" ? t("SQL into the SAP HANA staging schema") : t("Customer function module (legacy)");
const pathHow = (p: StagingPath): string =>
  p === "cockpit_file" ? t("Meridian writes the approved workbook into the project's Cockpit template. You upload the file in the Migration Cockpit. Meridian writes nothing to SAP.")
    : p === "hana_sql" ? t("Meridian inserts the approved records into the staging tables of the remote SAP HANA schema, in one transaction, with the defaults SAP asks of a direct write.")
      : t("Meridian calls a function module your team wrote. SAP does not document this way to fill staging tables, so it cannot be certified.");

export function usePaths(id: string) {
  const fx = useFixture();
  return useQuery({ queryKey: ["load", fx, "staging-paths", id], queryFn: () => getStagingPaths(id), retry: false });
}

/** The path chooser: every path with whether it can be used now and why not, whether it writes to SAP and whether it is
 * certifiable, its SAP source and what of it is not verified. The default comes first and is marked. */
export function StagingPathChooser({ id, path, onPath }: { id: string; path: StagingPath; onPath: (p: StagingPath) => void }) {
  const q = usePaths(id);
  const d: StagingPaths | undefined = q.data;
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the staging paths")}>
      {d ? (
        <>
          <fieldset className="stg-paths">
            <legend className="mx-field-l">{t("How the records reach the staging tables")}</legend>
            {d.paths.map((p) => <PathOption key={p.id} p={p} chosen={p.id === path} recommended={p.id === d.default} onPick={() => onPath(p.id)} />)}
          </fieldset>
          {d.target && (d.target.system_type === "s4hana_onprem" || d.target.system_type === "s4hana_cloud") && d.target.id ? (
            <StagingDatabaseForm systemId={d.target.id} cloud={d.target.system_type === "s4hana_cloud"} />
          ) : null}
        </>
      ) : null}
    </Gate>
  );
}

function PathOption({ p, chosen, recommended, onPick }: { p: StagingPathInfo; chosen: boolean; recommended: boolean; onPick: () => void }) {
  const hint = `stg-path-${p.id}`;
  return (
    <label className="stg-path" data-chosen={chosen} data-off={!p.available}>
      <input type="radio" name="staging-path" value={p.id} checked={chosen} disabled={!p.available} onChange={onPick} aria-describedby={hint} />
      <span className="stg-path-body">
        <span className="stg-path-head">
          <strong>{pathName(p.id)}</strong>
          {recommended ? <Badge tone="go">{t("Recommended")}</Badge> : null}
          <Badge tone={p.certifiable ? "info" : "watch"}>{p.certifiable ? t("SAP-documented") : t("Not certifiable")}</Badge>
          <Badge tone="neutral">{p.writes ? t("Meridian writes to SAP") : t("Nothing written to SAP")}</Badge>
        </span>
        <span id={hint} className="stg-path-text">
          <span>{pathHow(p.id)}</span>
          {p.available ? null : <span className="mx-muted">{t("Not available: {why}", { why: p.reason ?? t("Unknown") })}</span>}
          <span className="mx-muted">{t("Source: {s}", { s: p.source })}</span>
          {p.interface ? <span className="mx-muted">{t("Interface register")}: <FieldChip code={p.interface} /></span> : null}
        </span>
        {p.unverified.length ? (
          <details className="stg-unverified">
            <summary>{t("{n, plural, one {# point not verified} other {# points not verified}}", { n: p.unverified.length })}</summary>
            <ul>{p.unverified.map((u) => <li key={u}>{u}</li>)}</ul>
          </details>
        ) : null}
      </span>
    </label>
  );
}

const EMPTY: StagingDatabase = { host: "", port: 443, user: "", schema: "", encrypt: true, validate_certificate: true };

/** The target's remote SAP HANA staging schema. The password is sent once and never shown again. On S/4HANA Cloud it is
 * the SAP HANA Cloud instance the Cockpit reaches through SAP_COM_0678, always over TLS with a validated certificate. */
export function StagingDatabaseForm({ systemId, cloud }: { systemId: string; cloud: boolean }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan()("manage_systems");
  const q = useQuery({ queryKey: ["load", fx, "staging-db", systemId], queryFn: () => getStagingDatabase(systemId), retry: false });
  const [draft, setDraft] = useState<StagingDatabase | null>(null);
  const [password, setPassword] = useState("");
  const [ask, setAsk] = useState(false);
  const stored = q.data?.staging_db ?? null;
  const v = draft ?? stored ?? EMPTY;
  const set = (patch: Partial<StagingDatabase>) => setDraft({ ...v, ...patch });
  const done = (msg: string) => () => {
    setDraft(null); setPassword(""); setAsk(false); toast(msg, "good");
    void qc.invalidateQueries({ queryKey: ["load", fx, "staging-db", systemId] });
    void qc.invalidateQueries({ queryKey: ["load", fx, "staging-paths"] });
  };
  const save = useMutation({
    mutationFn: () => saveStagingDatabase(systemId, { ...v, ...(cloud ? { encrypt: true, validate_certificate: true } : {}), ...(password ? { password } : {}) }),
    onSuccess: done(t("Staging database saved")),
    onError: (e) => toast(errorSentence(e, t("The staging database could not be saved")), "bad"),
  });
  const drop = useMutation({
    mutationFn: () => removeStagingDatabase(systemId),
    onSuccess: done(t("Staging database removed")),
    onError: (e) => { setAsk(false); toast(errorSentence(e, t("The staging database could not be removed")), "bad"); },
  });
  const missing = !v.host.trim() || !v.user.trim() || !v.schema.trim() || (!q.data?.has_password && !password);
  const why = !can ? roleReason("manage_systems") : save.isPending ? t("Working…") : missing ? t("Fill in host, user, schema and password first.") : undefined;
  return (
    <details className="stg-db" open={!stored && can ? true : undefined}>
      <summary>{stored ? t("Staging database: {s} on {h}", { s: stored.schema, h: stored.host }) : t("Staging database: not set")}</summary>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the staging database")}>
        <p className="mx-muted">{cloud
          ? t("The SAP HANA Cloud schema the Migration Cockpit reaches through communication scenario SAP_COM_0678. It takes encrypted connections only, on port 443.")
          : t("The remote SAP HANA schema the Migration Cockpit project uses for its staging tables.")}</p>
        <p className="mx-muted">{t("The user needs SELECT on /1LT/DS_MAPPING, SYS.TABLE_COLUMNS and SYS.CONSTRAINTS, and INSERT on the staging tables.")}</p>
        <fieldset className="stg-db-grid" disabled={!can}>
          <Field label={t("Host")}><Input value={v.host} onChange={(e) => set({ host: e.target.value })} autoComplete="off" spellCheck={false} /></Field>
          <Field label={t("Port")}><Input type="number" min={1} max={65535} value={String(v.port)} onChange={(e) => set({ port: Number(e.target.value) || 0 })} /></Field>
          <Field label={t("Schema")}><Input value={v.schema} onChange={(e) => set({ schema: e.target.value })} autoComplete="off" spellCheck={false} /></Field>
          <Field label={t("Database user")}><Input value={v.user} onChange={(e) => set({ user: e.target.value })} autoComplete="off" spellCheck={false} /></Field>
          <Field label={t("Password")} hint={q.data?.has_password ? t("Stored. Leave it blank to keep it.") : t("Stored encrypted; never shown again.")}>
            <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          </Field>
          <Toggle label={t("Encrypted connection (TLS)")} checked={cloud || v.encrypt} disabled={cloud} onChange={(on) => set({ encrypt: on })} />
          <Toggle label={t("Validate the server certificate")} checked={cloud || v.validate_certificate} disabled={cloud} onChange={(on) => set({ validate_certificate: on })} />
        </fieldset>
        <div className="mx-links">
          <Button variant="primary" onClick={() => save.mutate()} disabled={!!why} title={why}>{save.isPending ? t("Working…") : t("Save the staging database")}</Button>
          {stored ? <Button onClick={() => setAsk(true)} disabled={!can || drop.isPending} title={!can ? roleReason("manage_systems") : undefined}>{t("Remove")}</Button> : null}
        </div>
      </Gate>
      <Confirm open={ask} title={t("Remove the staging database?")} confirmLabel={t("Remove")} cancelLabel={t("Cancel")} onConfirm={() => drop.mutate()} onCancel={() => setAsk(false)}>
        {t("The SQL path is then unavailable for this target. Approvals given with this staging database no longer hold.")}
      </Confirm>
    </details>
  );
}
