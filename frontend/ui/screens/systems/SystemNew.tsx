"use client";

import { useCrumbs } from "@/ui/screens/flow";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { t } from "@/lib/v2/i18n";
import { useV2Session } from "@/lib/v2/hooks";
import { usePolicyPacks } from "@/lib/v2/step10-queries";
import { cronError, PRESETS } from "@/lib/v2/cron";
import { PullMode, usePullMode } from "@/ui/screens/runs/PullMode";
import { roleWord } from "@/lib/v2/people";
import { VIEW_AS_ROLES } from "@/lib/v2/view-as";
import { createProfile } from "@/lib/api/v2/sys";
import { applyPolicyPack } from "@/lib/api/v2/step10";
import { inviteUser } from "@/lib/api/v2/admin";
import { Button, Card, Chip, EmptyState, ErrorState, Field, Input, PageHeader, Select, Skeleton, Stepper, useToast } from "@/ui/kit";
import { errMsg } from "./shared";
import { ConnectForm } from "./ConnectForm";

const EMAIL_EG = ["name", "example.invalid"].join("@");
const STEPS = ["connect", "packs", "schedule", "invite"] as const;
type Step = (typeof STEPS)[number];

/** The connect wizard (J10). The password lives in component state only until the system is registered, then it is dropped. */
export function SystemNew() {
  const crumbs = useCrumbs();
  const router = useRouter();
  const toast = useToast();
  const { can } = useV2Session();
  const allowed = can("manage_systems");

  const [step, setStep] = useState<Step>("connect");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<{ id: string; name: string } | null>(null);
  const [packs, setPacks] = useState<string[]>([]);
  const [domain, setDomain] = useState("");
  const [cron, setCron] = useState(PRESETS[1]?.value ?? "0 2 * * *");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("data_steward");

  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key); setError(null);
    try { await fn(); } catch (e) { setError(errMsg(e)); } finally { setBusy(null); }
  };

  const pull = usePullMode(step === "schedule" ? created?.id ?? "" : "", domain.trim() ? [domain.trim()] : []);
  const packQ = usePolicyPacks(step === "packs");
  const next = (from: Step) => setStep(STEPS[STEPS.indexOf(from) + 1] ?? "invite");
  const finish = () => router.push(created ? `/s/${created.id}` : "/s");

  if (!allowed) return (
    <div className="mx-col">
      <PageHeader crumbs={crumbs("systems", t("Connect a system"))} title={t("Connect a system")} />
      <EmptyState heading={t("You cannot connect systems")} body={t("Ask a programme lead for the manage systems permission.")} action={<Button variant="secondary" href="/s">{t("All systems")}</Button>} />
    </div>
  );

  const labelSteps = STEPS.map((id) => ({ id, label: id === "connect" ? t("Connect") : id === "packs" ? t("Policy packs") : id === "schedule" ? t("Schedule runs") : t("Invite people") }));

  return (
    <div className="mx-col">
      <PageHeader crumbs={crumbs("systems", t("Connect a system"))} title={t("Connect a system")} actions={<Button variant="secondary" href="/s">{t("All systems")}</Button>} stepper={<Stepper steps={labelSteps} current={STEPS.indexOf(step)} label={t("Connection steps")} />} />
      {error ? <ErrorState heading={t("That did not work")} body={error} /> : null}

      {step === "connect" ? <ConnectForm onConnected={(s) => { setCreated(s); setStep("packs"); }} /> : null}

      {step === "packs" ? (
        <Card title={t("Choose policy packs")} sub={t("A pack turns on the rules a regulator or standard expects. You can change this later.")}>
          {packQ.isLoading ? <Skeleton lines={4} label={t("Loading policy packs")} /> : packQ.isError ? <ErrorState heading={t("Policy packs did not load")} retryLabel={t("Try again")} onRetry={() => void packQ.refetch()} /> : !packQ.data?.packs.length ? (
            <EmptyState heading={t("No policy packs")} body={t("This deployment has no packs to apply.")} />
          ) : (
            <div className="mx-links">{packQ.data.packs.map((p) => <Chip key={p.id} selected={packs.includes(p.id) || p.applied} onClick={() => setPacks((s) => (s.includes(p.id) ? s.filter((x) => x !== p.id) : [...s, p.id]))}>{p.name}</Chip>)}</div>
          )}
          <div className="mx-links">
            <Button variant="primary" disabled={busy !== null} title={busy !== null ? t("Wait for the last action to finish.") : undefined} onClick={() => void run("packs", async () => { for (const id of packs) await applyPolicyPack(id); next("packs"); })}>{packs.length ? t("Apply and continue") : t("Continue")}</Button>
            <Button variant="secondary" onClick={() => next("packs")}>{t("Skip")}</Button>
          </div>
        </Card>
      ) : null}

      {step === "schedule" && created ? (
        <Card title={t("Schedule runs")} sub={t("Pick a domain and how often to read it.")}>
          <div className="mx-col">
            <Field label={t("Domain")}><Input value={domain} placeholder="material_master" onChange={(e) => setDomain(e.target.value)} /></Field>
            <Field label={t("Schedule")} error={cronError(cron)}><Select value={cron} options={PRESETS.filter((p) => p.value !== "custom").map((p) => ({ value: p.value, label: p.label }))} onChange={(e) => setCron(e.target.value)} /></Field>
            <PullMode pull={pull} compact />
            <div className="mx-links">
              <Button variant="primary" disabled={busy !== null || !domain.trim() || Boolean(cronError(cron))} title={!domain.trim() ? t("Type the domain to schedule first.") : cronError(cron) ?? t("Add the schedule with the pull chosen above.")} onClick={() => void run("sched", async () => { await createProfile(created.id, { system_id: created.id, domain: domain.trim(), tables: [], schedule_cron: cron, extraction_mode: pull.delta ? "delta" : "full" }); next("schedule"); })}>{t("Add schedule")}</Button>
              <Button variant="secondary" title={t("Add a schedule later from the system page.")} onClick={() => next("schedule")}>{t("Skip")}</Button>
            </div>
          </div>
        </Card>
      ) : null}

      {step === "invite" ? (
        <Card title={t("Invite people")} sub={t("They get an email invitation with this system as their scope.")}>
          <div className="mx-col">
            <Field label={t("Email")}><Input type="email" value={email} placeholder={EMAIL_EG} onChange={(e) => setEmail(e.target.value)} /></Field>
            <Field label={t("Role")}><Select value={role} options={VIEW_AS_ROLES.map((r) => ({ value: r, label: roleWord(r) }))} onChange={(e) => setRole(e.target.value)} /></Field>
            <div className="mx-links">
              <Button variant="primary" disabled={busy !== null || !email.includes("@")} title={!email.includes("@") ? t("Enter a valid email address.") : busy !== null ? t("Wait for the last action to finish.") : undefined} onClick={() => void run("invite", async () => { await inviteUser({ email: email.trim(), grants: [{ role_key: role, system_id: created?.id ?? null }] }); toast(t("Invitation sent."), "good"); setEmail(""); })}>{t("Send invitation")}</Button>
              <Button variant="secondary" onClick={finish}>{t("Open the system")}</Button>
            </div>
          </div>
        </Card>
      ) : null}
    </div>
  );
}
