"use client";

/**
 * Production writes: whether a production system is open to writes from Meridian (api/services/live_write_gate.py).
 * Write-back, golden records, change requests and the SuccessFactors move write to a production system only once an
 * administrator opens it; migration loads never do. Opening or closing voids every approval given before, because the
 * setting is part of the target's fingerprint, so the change goes through a sheet that says so.
 */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { getProductionWrites, productionRefusal, setProductionWrites, type ProductionRefusalCode, type ProductionWritesChange } from "@/lib/api/v2/sys";
import { formatDate } from "@/lib/format";
import { runKeys, useSystemsExtended } from "@/lib/v2/runs-queries";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import type { SAPSystemExtended } from "@/types/api";
import { Badge, Button, Card, EmptyState, ErrorState, FieldChip, Skeleton, Timeline, useSheet, useToast } from "@/ui/kit";
import "./systems.css";

type Sys = Pick<SAPSystemExtended, "id" | "name" | "environment" | "system_type" | "production_writes_allowed">;

/** The gate reads these labels as production (live_write_gate._PRODUCTION_RE); the API stores PRD for new systems. */
export const isProductionEnv = (env: string | null | undefined): boolean => /^\s*(prd|prod|production|live|productive|prod[-_ ]?system)\s*$/i.test(env ?? "");

export const prodWritesKey = (fx: boolean, id: string) => ["v2", "production-writes", fx, id] as const;

function useProductionWrites(id: string, enabled: boolean) {
  const fx = useFixture();
  return useQuery({ queryKey: prodWritesKey(fx, id), queryFn: () => getProductionWrites(id), retry: false, enabled });
}

const changeLine = (c: ProductionWritesChange): string => {
  const who = c.actor ?? t("an automated change");
  const at = formatDate(c.at, "datetime");
  return c.enabled ? t("Opened by {who} on {when}", { who, when: at }) : t("Closed by {who} on {when}", { who, when: at });
};

/** State, who changed it last and, for a person who manages systems, the button that opens the sheet. `full` adds the history. */
export function ProductionWrites({ s, full = false }: { s: Sys; full?: boolean }) {
  const manage = useV2Session().can("manage_systems");
  const q = useProductionWrites(s.id, isProductionEnv(s.environment));
  const sheets = useSheet();
  if (!isProductionEnv(s.environment)) return null;
  const open = q.data?.production_writes_allowed ?? !!s.production_writes_allowed;
  const last = q.data?.changes[0];
  const state = <Badge tone={open ? "watch" : "neutral"}>{open ? t("Open to writes") : t("Closed to writes")}</Badge>;
  const line = q.isLoading ? <Skeleton lines={1} label={t("Loading who changed it")} />
    : q.isError ? <p className="mx-muted">{t("Who changed it could not be read.")} <Button variant="ghost" onClick={() => void q.refetch()}>{t("Try again")}</Button></p>
    : <p className="mx-muted">{last ? changeLine(last) : t("Never opened. Meridian writes nothing to this system.")}</p>;
  const action = manage
    ? <Button variant="secondary" onClick={() => sheets.open(PRODUCTION_WRITES_SHEET, s.id)}>{open ? t("Close to writes") : t("Open to writes")}</Button>
    : null;

  if (!full) {
    return (
      <div className="sy-prod" aria-label={t("Production writes")} role="group">
        <div className="sy-prod-h"><strong>{t("Production writes")}</strong>{state}</div>
        {line}
        {!manage && !open ? <p className="mx-muted">{t("An administrator who manages systems opens it.")}</p> : null}
        {action ? <div>{action}</div> : null}
      </div>
    );
  }
  return (
    <div id="production-writes">
      <Card title={t("Production writes")} sub={open ? t("Meridian may write approved changes to this production system.") : t("Meridian writes nothing to this production system until an administrator opens it.")} action={action ?? undefined}>
        <div className="mx-col">
          <div className="sy-prod-h">{state}</div>
          {line}
          <ul className="sy-prod-list">
            <li>{t("Covers write-back of approved fixes, golden records, change requests and the SuccessFactors move.")}</li>
            <li>{t("Migration loads are refused for a production system whether it is open or not.")}</li>
            <li>{t("Opening or closing voids every approval given before for this system.")}</li>
          </ul>
          {!manage ? <p className="mx-muted">{t("Only a person who manages systems can open or close it.")}</p> : null}
          {q.isError ? <ErrorState heading={t("The history could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
            : q.data && q.data.changes.length > 1 ? (
              <>
                <h3>{t("History")}</h3>
                <Timeline label={t("Openings and closings of {name}", { name: s.name })}
                  events={q.data.changes.map((c, i) => ({ id: `${c.at}-${i}`, at: formatDate(c.at, "datetime"), title: c.enabled ? t("Opened to writes") : t("Closed to writes"), note: c.actor ?? undefined }))} />
              </>
            ) : null}
        </div>
      </Card>
    </div>
  );
}

/** The id of the sheet in ui/sheets.ts; `?open=production-writes:{system id}` deep links to it. */
export const PRODUCTION_WRITES_SHEET = "production-writes";

/**
 * The confirmation, a registered sheet (ui/sheets.ts) so it sits over the page and a refusal can link straight to it:
 * what opening allows, what stays refused, and that earlier approvals become void. Nothing is sent before the
 * acknowledgement. It reads the system and its state itself, so a deep link with only the id works.
 */
export function ProductionWritesSheet({ id }: { id: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const sheets = useSheet();
  const manage = useV2Session().can("manage_systems");
  const systems = useSystemsExtended();
  const s = systems.data?.find((x) => x.id === id);
  const q = useProductionWrites(id, !!s && isProductionEnv(s.environment));
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (systems.isLoading || q.isLoading) return <Skeleton lines={6} label={t("Loading the system")} />;
  if (systems.isError) return <ErrorState heading={t("This system could not be loaded")} retryLabel={t("Try again")} onRetry={() => void systems.refetch()} />;
  if (!s) return <EmptyState heading={t("System not found")} body={t("It may have been removed.")} />;
  if (!isProductionEnv(s.environment)) return <EmptyState heading={t("{name} is not a production system", { name: s.name })} body={t("Writes to quality and development systems need no opening; the approval and the other checks still apply.")} />;
  if (!manage) return <EmptyState heading={t("Only a person who manages systems can open or close it.")} body={t("Ask a person who manages systems to open it. Opening voids earlier approvals, so this is approved again afterwards.")} />;
  if (q.isError) return <ErrorState heading={t("The history could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const open = q.data?.production_writes_allowed ?? !!s.production_writes_allowed;
  const next = !open;
  const go = async () => {
    setBusy(true); setErr(null);
    try {
      await setProductionWrites(s.id, next);
      toast(next ? t("{name} is open to writes from Meridian.", { name: s.name }) : t("{name} is closed to writes from Meridian.", { name: s.name }), "good");
      await Promise.all([qc.invalidateQueries({ queryKey: runKeys.systems(fx) }), qc.invalidateQueries({ queryKey: prodWritesKey(fx, s.id) })]);
      sheets.close();
    } catch (e) { setErr(errorSentence(e, t("The setting was not changed. Try again."))); } finally { setBusy(false); }
  };
  const title = next ? t("Open {name} to writes?", { name: s.name }) : t("Close {name} to writes?", { name: s.name });
  return (
    <div className="mx-col sy-prod-sheet" role="group" aria-label={title}>
      <h2>{title}</h2>
      {next ? (
        <>
          <h3>{t("What opening allows")}</h3>
          <p>{t("Meridian may then write these to {name}, each after a second person approved it:", { name: s.name })}</p>
          <ul className="sy-prod-list">
            <li>{t("Write-back of approved fixes (BAPI calls and batch write-back)")}</li>
            <li>{t("Golden record write-back")}</li>
            <li>{t("Change requests saved in SAP")}</li>
            <li>{t("The SuccessFactors move into this instance, and its undo")}</li>
          </ul>
          <h3>{t("What stays refused")}</h3>
          <p>{t("Migration loads (staging tables, S/4HANA Cloud, Ariba, Concur and Fieldglass loads) never write to a production system, open or not.")}</p>
        </>
      ) : (
        <>
          <h3>{t("What closing stops")}</h3>
          <p>{t("Every write from Meridian to {name} is refused from now on: write-back, golden records, change requests and moves. A send already connected to SAP finishes; every send that connects after this is refused.", { name: s.name })}</p>
        </>
      )}
      <h3>{t("Still checked before every write")}</h3>
      <p>{t("The live write-back switch of this server, sandbox mode, four eyes on exactly what is sent, and one send at a time.")}</p>
      <p className="sy-banner" data-tone="bad" role="note">{next
        ? t("Every approval given before for writes to {name} becomes void. A second person approves each again after the opening.", { name: s.name })
        : t("Every approval given before for writes to {name} becomes void, and opening it again does not bring them back.", { name: s.name })}</p>
      <label className="sy-ack">
        <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
        <span>{t("I understand that earlier approvals for this system become void.")}</span>
      </label>
      <p className="mx-muted">{t("The change is recorded in the audit log with your name and the time.")}</p>
      {err ? <p className="mx-error" role="alert">{err}</p> : null}
      <div className="mx-row">
        <Button variant="primary" disabled={!ack || busy} title={!ack ? t("Tick the acknowledgement first.") : busy ? t("Working on it, wait for it to finish.") : undefined} onClick={() => void go()}>
          {busy ? t("Saving") : next ? t("Open to writes") : t("Close to writes")}
        </Button>
        <Button variant="ghost" onClick={() => sheets.close()}>{t("Cancel")}</Button>
      </div>
    </div>
  );
}

/**
 * The gate's refusal of a production target, where a write-back, approval or move shows its reason: the code, what it
 * means, and for a person who manages systems a link to the control. Renders nothing for any other reason.
 */
export function ProductionRefusal({ text, systemId }: { text: string | null | undefined; systemId?: string | null }) {
  const code = productionRefusal(text);
  return code ? <RefusalNote code={code} systemId={systemId} /> : null;
}

function RefusalNote({ code, systemId }: { code: ProductionRefusalCode; systemId?: string | null }) {
  const fx = useFixture();
  const manage = useV2Session().can("manage_systems");
  // With the target known, the link opens the sheet on the system itself; otherwise the Systems list, where every
  // production system shows its state.
  const href = withFixture(systemId ? `/s/${encodeURIComponent(systemId)}?open=${PRODUCTION_WRITES_SHEET}:${encodeURIComponent(systemId)}` : "/s", fx);
  if (code === "write_credential_missing") {
    const wcHref = withFixture(systemId ? `/s/${encodeURIComponent(systemId)}?tab=connection#write-credential` : "/s", fx);
    return (
      <div className="sy-refusal" data-testid="production-refusal" role="note">
        <FieldChip code={code} description={t("No write credential for the target")} />
        <p>{t("Nothing was sent. Meridian writes to SAP only with a separate write user, and the target has none yet.")}</p>
        {manage
          ? <p><Button variant="secondary" href={wcHref}>{t("Set the write credential on Systems")}</Button></p>
          : <p className="mx-muted">{t("Ask a person who manages systems to set the write credential of the target.")}</p>}
      </div>
    );
  }
  return (
    <div className="sy-refusal" data-testid="production-refusal" role="note">
      <FieldChip code={code} description={code === "production_not_opened" ? t("Production system not open to writes") : t("Migration loads never write to production")} />
      {code === "production_not_opened" ? (
        <>
          <p>{t("Nothing was sent. The target is a production system that no administrator has opened to writes from Meridian.")}</p>
          {manage
            ? <p><Button variant="secondary" href={href}>{t("Open production writes on Systems")}</Button></p>
            : <p className="mx-muted">{t("Ask a person who manages systems to open it. Opening voids earlier approvals, so this is approved again afterwards.")}</p>}
        </>
      ) : (
        <p>{t("Nothing was sent. A migration load never writes to a production system; pick a quality or development system as the target.")}</p>
      )}
    </div>
  );
}
