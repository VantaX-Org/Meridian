"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { t } from "@/lib/v2/i18n";
import { useV2Session } from "@/lib/v2/hooks";
import { useLicence } from "@/lib/v2/admin-queries";
import { useSystemModules, useSystemsExtended } from "@/lib/v2/runs-queries";
import { moduleText } from "@/lib/v2/labels";
import { extractModules } from "@/lib/api/v2/connectivity";
import { cancelJob } from "@/lib/api/v2/run-ops";
import { useLiveRuns } from "@/lib/api/next/live-runs";
import { Button, Card, Confirm, EmptyState, ErrorState, FieldChip, PageHeader, Stepper, useToast } from "@/ui/kit";
import { DelayedSkeleton, PullProgress, SapUnreachable } from "@/ui/kit/DStates";
import { useCrumbs } from "@/ui/screens/flow";
import "./setup.css";
import { PullMode, usePullMode } from "@/ui/screens/runs/PullMode";
import { ConnectForm } from "@/ui/screens/systems/ConnectForm";
import { errMsg } from "@/ui/screens/systems/shared";

type Sys = { id: string; name: string };

/** First-run setup (D-Onboard): confirm the licence, connect a system, pick objects, start the first pull. It composes existing calls; no setup endpoint exists. */
export function Setup() {
  const crumbs = useCrumbs();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useV2Session();
  const [step, setStep] = useState(0);
  const [sys, setSys] = useState<Sys | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [job, setJob] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stopAsk, setStopAsk] = useState(false);

  const lic = useLicence();
  const systems = useSystemsExtended();
  const mods = useSystemModules(sys?.id ?? "", step >= 2);
  const live = useLiveRuns();
  const run = live.runs.find((r) => r.id === job);
  const pull = usePullMode(step >= 3 ? sys?.id ?? "" : "", picked);

  const title = t("Set up Meridian");
  if (!can("manage_systems")) return (
    <div className="mx-col">
      <PageHeader crumbs={crumbs("systems", title)} title={title} />
      <EmptyState heading={t("You cannot set up systems")} body={t("Ask a programme lead for the manage systems permission.")} action={<Button variant="secondary" href="/s">{t("All systems")}</Button>} />
    </div>
  );

  const licensed = new Set(lic.data?.enabled_modules ?? []);
  const known = (m: string) => licensed.size === 0 || licensed.has(m);
  const available = (mods.data ?? []).filter((m) => m.enabled);
  const brief = lic.data
    ? t("Licensed to {company}, {days} days left. {count} systems connected so far.", { company: lic.data.company_name, days: lic.data.days_remaining, count: systems.data?.length ?? 0 })
    : t("Four short steps take you from a licence to your first pull.");

  const steps = [
    { id: "licence", label: t("Confirm licence") },
    { id: "connect", label: t("Connect a system") },
    { id: "objects", label: t("Pick objects") },
    { id: "pull", label: t("Start first pull") },
  ];

  const start = async () => {
    if (!sys) return;
    setBusy(true); setError(null);
    try {
      const r = await extractModules(sys.id, picked, undefined, pull.delta);
      setJob(r.job_id);
      void qc.invalidateQueries({ queryKey: ["live-runs"] });
      toast(t("First pull started."), "good");
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const stop = async () => {
    setStopAsk(false);
    if (!job) return;
    try { await cancelJob(job); toast(t("Pull stopped."), "good"); void live.refetch(); } catch (e) { setError(errMsg(e)); }
  };

  return (
    <div className="mx-col">
      <PageHeader crumbs={crumbs("systems", title)} title={title} context={brief} />
      <Stepper steps={steps} current={step} label={t("Setup steps")} onStep={(id) => { const i = steps.findIndex((s) => s.id === id); if (i < step) setStep(i); }} />
      {error ? <ErrorState heading={t("That did not work")} body={error} retryLabel={t("Dismiss")} onRetry={() => setError(null)} /> : null}

      {step === 0 ? (
        <Card title={t("Your licence")}>
          {lic.isLoading ? <DelayedSkeleton lines={3} /> : lic.isError || !lic.data ? (
            <ErrorState heading={t("Could not read the licence")} body={t("Check that the server is running, then try again.")} retryLabel={t("Try again")} onRetry={() => void lic.refetch()} />
          ) : (
            <div className="mx-col">
              <p>{t("{company}, {tier} tier, {used} of {seats} seats in use, {days} days left.", { company: lic.data.company_name, tier: lic.data.tier, used: lic.data.seats_used, seats: lic.data.seats, days: lic.data.days_remaining })}</p>
              <div className="mx-table">
                <table aria-label={t("Licensed objects")}>
                  <thead><tr><th scope="col">{t("Module")}</th><th scope="col">{t("Status")}</th></tr></thead>
                  <tbody>{lic.data.enabled_modules.map((m) => <tr key={m}><td><FieldChip code={m} description={moduleText(m)} /></td><td>{t("Licensed")}</td></tr>)}</tbody>
                </table>
              </div>
              <div className="su-bar"><Button onClick={() => setStep(1)} disabled={!lic.data.valid}>{t("Confirm licence")}</Button></div>
              {!lic.data.valid ? <p className="mx-muted">{t("The licence is not valid. Ask your administrator to load a new one.")}</p> : null}
            </div>
          )}
        </Card>
      ) : null}

      {step === 1 ? (
        <div className="mx-col">
          {(systems.data ?? []).length ? (
            <Card title={t("Use a connected system")}>
              <div className="mx-row">{(systems.data ?? []).map((s) => <Button key={s.id} variant="secondary" onClick={() => { setSys({ id: s.id, name: s.name }); setStep(2); }}>{s.name}</Button>)}</div>
            </Card>
          ) : null}
          <ConnectForm onConnected={(s) => { setSys(s); setStep(2); }} />
        </div>
      ) : null}

      {step === 2 && sys ? (
        <Card title={t("Pick objects from {system}", { system: sys.name })}>
          {mods.isLoading ? <DelayedSkeleton lines={4} /> : mods.isError ? <SapUnreachable system={sys.name} onRetry={() => void mods.refetch()} /> : available.length === 0 ? (
            <EmptyState heading={t("No objects to pull")} body={t("This system has no objects switched on. Switch some on in Systems, then come back.")} action={<Button variant="secondary" href="/admin/system">{t("Open systems")}</Button>} />
          ) : (
            <div className="mx-col">
              <ul className="mx-col" aria-label={t("Objects")}>
                {available.map((m) => (
                  <li key={m.module}>
                    <label className="mx-row">
                      <input type="checkbox" checked={picked.includes(m.module)} disabled={!known(m.module)} onChange={(e) => setPicked(e.target.checked ? [...picked, m.module] : picked.filter((x) => x !== m.module))} />
                      <FieldChip code={m.module} description={moduleText(m.module)} />
                      <span className="mx-muted">{known(m.module) ? t("{n} rows so far", { n: m.row_count }) : t("Not in your licence")}</span>
                    </label>
                  </li>
                ))}
              </ul>
              <div className="su-bar"><Button onClick={() => setStep(3)} disabled={picked.length === 0} title={picked.length === 0 ? t("Pick at least one object first.") : t("Go to the first pull.")}>{t("Continue")}</Button></div>
            </div>
          )}
        </Card>
      ) : null}

      {step === 3 && sys ? (
        <Card title={t("First pull")}>
          {!job ? (
            <div className="mx-col">
              <p>{t("Meridian will pull {count} objects from {system}. You can stop at any time.", { count: picked.length, system: sys.name })}</p>
              <PullMode pull={pull} compact />
              <div className="su-bar"><Button onClick={() => void start()} disabled={busy} title={busy ? t("The pull is starting.") : pull.delta ? t("Pull only what changed since the last pull.") : t("Pull every record of the picked objects.")}>{busy ? t("Starting") : t("Start the first pull")}</Button></div>
            </div>
          ) : run && run.state !== "completed" && run.state !== "failed" && run.state !== "cancelled" ? (
            <PullProgress object={picked.map(moduleText).join(", ")} done={run.rows ?? 0} total={Math.max(run.rows ?? 0, run.step?.total ?? 0, 1)} onStop={() => setStopAsk(true)} />
          ) : (
            <div className="mx-col">
              <p>{run?.state === "failed" ? t("The pull failed: {reason}. Check the connection and start it again.", { reason: run.error ?? t("no reason given") }) : run ? t("The first pull finished with {rows} rows.", { rows: run.rows ?? 0 }) : t("The pull is queued. Progress shows here once it starts.")}</p>
              <Button href="/runs">{t("See all runs")}</Button>
            </div>
          )}
        </Card>
      ) : null}

      <Confirm open={stopAsk} title={t("Stop the pull?")} confirmLabel={t("Stop the pull")} cancelLabel={t("Keep pulling")} danger onConfirm={() => void stop()} onCancel={() => setStopAsk(false)}>
        <p>{t("Rows already pulled are kept. You can start again later.")}</p>
      </Confirm>
    </div>
  );
}
