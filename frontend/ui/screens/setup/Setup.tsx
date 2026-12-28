"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { useV2Session } from "@/lib/v2/hooks";
import { useLicence } from "@/lib/v2/admin-queries";
import { useSystemModules, useSystemsExtended } from "@/lib/v2/runs-queries";
import { moduleText } from "@/lib/v2/labels";
import { extractModules } from "@/lib/api/v2/connectivity";
import { cancelJob } from "@/lib/api/v2/run-ops";
import { useLiveRuns } from "@/lib/api/next/live-runs";
import { Button, Confirm, EmptyState, ErrorState, FieldChip, PageHeader, useAletheia, useToast } from "@/ui/kit";
import { Mark } from "@/ui/kit/Logo";
import { DelayedSkeleton, PullProgress, SapUnreachable } from "@/ui/kit/DStates";
import { useCrumbs } from "@/ui/screens/flow";
import { objectPath } from "@/ui/screens/object-tabs/TabFrame";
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
    const [chosen, setChosen] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [job, setJob] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stopAsk, setStopAsk] = useState(false);

  const lic = useLicence();
  const systems = useSystemsExtended();
  const sys: Sys | null = (() => { const l = systems.data ?? []; const s = l.find((x) => x.id === chosen) ?? l.find((x) => x.is_active) ?? l[0]; return s ? { id: s.id, name: s.name } : null; })();
  const mods = useSystemModules(sys?.id ?? "");
  const live = useLiveRuns();
  const run = live.runs.find((r) => r.id === job);
  const pull = usePullMode(sys?.id ?? "", picked);
  const aletheia = useAletheia();
  const session = useV2Session();

  const title = t("Set up Meridian");
  if (!can("manage_systems")) return (
    <div className="mx-col">
      <PageHeader crumbs={crumbs("systems", title)} title={title} />
      <EmptyState heading={t("You cannot set up systems")} body={t("Ask a programme lead for the manage systems permission.")} action={<Button variant="secondary" href="/s">{t("All systems")}</Button>} />
    </div>
  );

  const licensed = new Set(lic.data?.enabled_modules ?? []);
  const known = (m: string) => licensed.size === 0 || licensed.has(m);
  const available = (mods.data ?? []).filter((m) => m.enabled && known(m.module));
  const connected = (systems.data ?? []).filter((s) => s.health_status === "healthy");
  const running = !!run && run.state !== "completed" && run.state !== "failed" && run.state !== "cancelled";
  const at = !sys ? 1 : job && !running ? 3 : 2;
  const rail = [
    { n: 1, h: t("Accept the invite"), p: t("Set a password or use company sign-in") },
    { n: 2, h: t("Check the systems"), p: t("An admin connects SAP once") },
    { n: 3, h: t("Pull the first object"), p: t("Read-only, runs in the background") },
    { n: 4, h: t("Read the first score"), p: t("Version 1, in plain words") },
    { n: 5, h: t("Start the clean cycle"), p: t("Export, fix, import, score again") },
  ];
  const stateOf = (n: number) => (n - 1 < at ? "done" : n - 1 === at ? "now" : "next");
  const first = available[0]?.module;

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
  const num = (n: number, s: string) => <span className="su-n" data-s={s} aria-hidden>{n}</span>;

  return (
    <div className="su-fr">
      <aside className="su-rail" aria-label={t("Setup steps")}>
        <span className="su-brand"><Mark size={24} />{t("Meridian")}</span>
        <h2>{t("From invite to a first score in five steps.")}</h2>
        <p>{t("You can stop after any step. Meridian remembers where you are and Home shows the next one.")}</p>
        <ol>
          {rail.map((r) => (
            <li key={r.n} aria-current={stateOf(r.n) === "now" ? "step" : undefined}>
              {num(r.n, stateOf(r.n))}
              <span><b>{r.h}</b><br />{r.p}</span>
            </li>
          ))}
        </ol>
        <div className="su-rule" aria-hidden>
          <i data-g="70" /><i data-g="85" />
          <span>40</span><span>{t("70 held below")}</span><span>{t("85 ready")}</span><span>100</span>
        </div>
        <small>{t("Your first score lands on this line.")}</small>
      </aside>
      <div className="su-main">
        <PageHeader crumbs={crumbs("systems", t("Set up Meridian"))} title={title} context={lic.data ? t("Licensed to {company}, {days} days left. {count} systems connected so far.", { company: lic.data.company_name, days: lic.data.days_remaining, count: connected.length }) : t("Four short steps take you from a licence to your first pull.")} />
        {error ? <ErrorState heading={t("That did not work")} body={error} retryLabel={t("Dismiss")} onRetry={() => setError(null)} /> : null}
        <div className="su-two">
          <section className="su-card">
            <h2>{num(1, "done")}{t("You are in")}</h2>
            <p className="su-sub">{t("Signed in as {name}, {role}.", { name: session.name || session.email || t("you"), role: session.label })}</p>
            <p>{t("Your role lets you see the objects assigned to you, clean them and approve fixes. An admin can change this under Setup, People and licence.")}</p>
            <Button variant="ghost" href="/help" title={t("Read what each role can do.")}>{t("See what your role can do")}</Button>
          </section>
          <section className="su-card">
            <h2>{num(2, systems.data?.length ? "done" : "now")}{t("Systems connected")}</h2>
            <p className="su-sub">{systems.isLoading ? t("Loading") : t("{count} of {total} systems are healthy.", { count: connected.length, total: systems.data?.length ?? 0 })}</p>
            {(systems.data ?? []).length ? (
              <ul className="su-list">
                {(systems.data ?? []).map((s) => (
                  <li key={s.id}>
                    <span><b>{s.name}</b><br /><small>{s.description ?? s.system_type}</small></span>
                    <button type="button" className="su-sys" data-ok={s.health_status === "healthy"} aria-pressed={sys?.id === s.id} title={t("Use {system} for the first pull.", { system: s.name })} onClick={() => setChosen(s.id)}>
                      <span className="mx-dot" aria-hidden />{s.health_status === "healthy" ? t("Connected") : t("Needs attention")}
                    </button>
                  </li>
                ))}
              </ul>
            ) : <ConnectForm onConnected={(s) => setChosen(s.id)} />}
            <Button variant="ghost" href="/s" title={t("Open the list of systems.")}>{t("Open systems")}</Button>
          </section>
        </div>

        <section className="su-card" data-now>
          <h2>{num(3, at >= 3 ? "done" : "now")}{t("Pick the objects for the first pull")}</h2>
          <p className="su-sub">{t("Only objects in your licence are listed. Row counts come from the connected system.")}</p>
          {!sys ? <EmptyState heading={t("No system yet")} body={t("Connect a system above, then pick its objects here.")} /> : mods.isLoading ? <DelayedSkeleton lines={4} /> : mods.isError ? <SapUnreachable system={sys.name} onRetry={() => void mods.refetch()} /> : available.length === 0 ? (
            <EmptyState heading={t("No objects to pull")} body={t("This system has no objects switched on. Switch some on in Systems, then come back.")} action={<Button variant="secondary" href="/admin/system">{t("Open systems")}</Button>} />
          ) : (
            <div className="mx-table">
              <table aria-label={t("Objects")}>
                <thead><tr><th scope="col">{t("Pull")}</th><th scope="col">{t("Object")}</th><th scope="col">{t("System")}</th><th scope="col">{t("Records")}</th></tr></thead>
                <tbody>
                  {available.map((m) => (
                    <tr key={m.module}>
                      <td><input type="checkbox" aria-label={t("Pull {object}", { object: moduleText(m.module) })} checked={picked.includes(m.module)} onChange={(e) => setPicked(e.target.checked ? [...picked, m.module] : picked.filter((x) => x !== m.module))} /></td>
                      <td><FieldChip code={m.module} description={moduleText(m.module)} /></td>
                      <td>{sys.name}</td>
                      <td>{m.row_count ? whole(m.row_count) : t("Not counted")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {sys && picked.length ? <PullMode pull={pull} compact /> : null}
          {running && run ? <PullProgress object={picked.map(moduleText).join(", ")} done={run.rows ?? 0} total={Math.max(run.rows ?? 0, run.step?.total ?? 0, 1)} onStop={() => setStopAsk(true)} /> : job ? (
            <p role="status">{run?.state === "failed" ? t("The pull failed: {reason}. Check the connection and start it again.", { reason: run.error ?? t("no reason given") }) : run ? t("The first pull finished with {rows} rows.", { rows: run.rows ?? 0 }) : t("The pull is queued. Progress shows here once it starts.")}</p>
          ) : null}
          <div className="su-bar">
            <Button onClick={() => void start()} disabled={busy || !sys || picked.length === 0 || running} title={picked.length === 0 ? t("Pick at least one object first.") : busy ? t("The pull is starting.") : pull.delta ? t("Pull only what changed since the last pull.") : t("Pull every record of the picked objects.")}>{busy ? t("Starting") : t("Start the first pull")}</Button>
            <span className="su-sub">{t("Pulling reads only. Nothing is written to SAP.")}</span>
          </div>
        </section>

        <div className="su-three">
          <section className="su-card" data-quiet>
            <h2>{num(4, "next")}{t("Read your first score")}</h2>
            <p>{t("When the pull ends, Meridian scores the object as Version 1 and writes the briefing in plain words: what is wrong, how many records, who fixes it.")}</p>
            <Button variant="ghost" href={first ? objectPath("_", first) : "/o"} title={t("Open an object to see how a score reads.")}>{t("See an example object")}</Button>
          </section>
          <section className="su-card" data-quiet>
            <h2>{num(5, "next")}{t("Start the clean cycle")}</h2>
            <p>{t("Export the workbook, fix, import, score again. Choose Manual or Auto per object. Held items go to the steward for that data type.")}</p>
            <Button variant="ghost" href="/work" title={t("Open the fix flow.")}>{t("See the fix flow")}</Button>
          </section>
          <section className="su-card">
            <h2>{t("Need a hand?")}</h2>
            <p>{t("Help explains the first pull. Aletheia answers questions about any screen.")}</p>
            <div className="mx-col">
              <Button variant="secondary" href="/help" title={t("Open the help page.")}>{t("Open help")}</Button>
              <Button variant="secondary" onClick={() => aletheia.setOpen(true)} title={t("Ask Aletheia about this screen.")}>{t("Ask Aletheia")}</Button>
            </div>
          </section>
        </div>
      </div>

      <Confirm open={stopAsk} title={t("Stop the pull?")} confirmLabel={t("Stop the pull")} cancelLabel={t("Keep pulling")} danger onConfirm={() => void stop()} onCancel={() => setStopAsk(false)}>
        <p>{t("Rows already pulled are kept. You can start again later.")}</p>
      </Confirm>
    </div>
  );
}
