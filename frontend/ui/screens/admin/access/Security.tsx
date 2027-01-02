"use client";

/**
 * Two-step sign-in on Me, and the organisation's session rules on Admin, Sign in. The flows themselves live in the
 * kit (ui/kit/mfa); this file puts them in cards with every state: loading, could not load, single sign-on, off, on.
 */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { disableMfa, getMfaStatus, getSessionPolicy, newRecoveryCodes, putSessionPolicy, type SessionPolicy } from "@/lib/api/mfa";
import { apiErrorMessage } from "@/lib/error";
import { t, tx } from "@/lib/v2/i18n";
import { Badge, Button, Card, CodeForm, EmptyState, ErrorState, Field, MfaEnrol, MfaPassword, Select, Sheet, Skeleton, Toggle, useToast } from "@/ui/kit";
import { Facts, day, useCan, useSync } from "../common";

const mfaKey = (fx: boolean) => ["v2", "auth", fx, "mfa"] as const;

/** Me: turn two-step sign-in on or off, and make new recovery codes. */
export function TwoStepCard() {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: mfaKey(fx), queryFn: getMfaStatus, retry: false });
  const [open, setOpen] = useState<"enrol" | "codes" | "off" | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [password, setPassword] = useState("");
  const refresh = () => void qc.invalidateQueries({ queryKey: mfaKey(fx) });
  const close = () => { setOpen(null); setCodes(null); setPassword(""); };
  const s = q.data;

  const sub = !s ? undefined : !s.available ? t("Handled by your organisation's sign-in") : s.enrolled ? t("On") : s.required ? t("Required, not set up") : t("Off");
  return (
    <Card title={t("Two-step sign-in")} sub={sub} action={s?.available ? (s.enrolled ? <Badge tone="go">{t("On")}</Badge> : <Badge tone={s.required ? "stop" : "neutral"}>{t("Off")}</Badge>) : undefined}>
      {q.isLoading ? <Skeleton lines={3} label={t("Loading two-step sign-in")} />
        : q.isError ? <ErrorState heading={t("Two-step sign-in could not be loaded")} body={tx(apiErrorMessage(q.error))} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : !s ? null
        : !s.available ? (
          <EmptyState heading={t("Your organisation's sign-in handles this")} body={t("You signed in with single sign-on, so your identity provider asks for the second step. Approvals of live writes send you there to confirm.")} />
        ) : !s.enrolled ? (
          <div className="mx-col">
            <p className="mx-muted">{s.required
              ? t("Your role or your organisation requires it. Set it up now: you need your password and an authenticator app on your phone.")
              : t("Ask for a code from an authenticator app on your phone as well as your password. Approving a live write then asks for the code instead of the password.")}</p>
            <div className="mx-links"><Button variant="primary" onClick={() => setOpen("enrol")}>{t("Set up two-step sign-in")}</Button></div>
          </div>
        ) : (
          <div className="mx-col">
            <Facts items={[
              [t("On since"), day(s.enabled_at)],
              [t("Recovery codes left"), String(s.recovery_codes_left)],
              [t("Required"), s.required ? t("Yes, by your role or your organisation") : t("No")],
            ]} />
            {s.recovery_codes_left <= 3 ? <p className="mx-muted" role="status">{t("Few recovery codes are left. Make new ones so you can still sign in if you lose your phone.")}</p> : null}
            <div className="mx-links">
              <Button variant="secondary" onClick={() => setOpen("codes")}>{t("New recovery codes")}</Button>
              <Button variant="ghost" disabled={s.required} title={s.required ? t("Your role or your organisation requires two-step sign-in.") : undefined} onClick={() => setOpen("off")}>{t("Turn off")}</Button>
            </div>
          </div>
        )}

      <Sheet open={open === "enrol"} onClose={close} label={t("Set up two-step sign-in")} closeLabel={t("Close")}>
        {open === "enrol" ? <MfaEnrol onDone={() => { close(); refresh(); toast(t("Two-step sign-in is on."), "good"); }} onCancel={close} /> : null}
      </Sheet>

      <Sheet open={open === "codes"} onClose={close} label={t("New recovery codes")} closeLabel={t("Close")}>
        {codes ? (
          <div className="mx-mfa">
            <p className="mx-mfa-lead">{t("Your old recovery codes no longer work. Keep these somewhere safe, away from your phone. They are shown only now.")}</p>
            <ul className="mx-mfa-codes" aria-label={t("Recovery codes")}>{codes.map((c) => <li key={c}>{c}</li>)}</ul>
            <div className="mx-mfa-actions">
              <Button variant="secondary" onClick={() => void navigator.clipboard?.writeText(codes.join("\n")).then(() => toast(t("Copied"), "good"), () => undefined)}>{t("Copy the codes")}</Button>
              <Button variant="primary" onClick={close}>{t("Done")}</Button>
            </div>
          </div>
        ) : open === "codes" ? (
          <div className="mx-mfa">
            <p className="mx-mfa-lead">{t("Type a code from your authenticator app. The old recovery codes stop working.")}</p>
            <CodeForm allowRecovery={false} submitLabel={t("Make new codes")} onSubmit={async (code) => {
              try { setCodes(await newRecoveryCodes(code)); refresh(); return null; } catch (e) { return tx(apiErrorMessage(e)); }
            }} secondary={<Button variant="ghost" onClick={close}>{t("Cancel")}</Button>} />
          </div>
        ) : null}
      </Sheet>

      <Sheet open={open === "off"} onClose={close} label={t("Turn off two-step sign-in")} closeLabel={t("Close")}>
        {open === "off" ? (
          <div className="mx-mfa">
            <p className="mx-mfa-lead">{t("Signing in then needs only your password, and approving a live write asks for the password again. Your other sessions end.")}</p>
            <MfaPassword value={password} onChange={setPassword} />
            <CodeForm autoFocus={false} submitLabel={t("Turn off")} onSubmit={async (code) => {
              if (!password) return t("Enter your password");
              try { await disableMfa(password, code); close(); refresh(); toast(t("Two-step sign-in is off."), "good"); return null; } catch (e) { return tx(apiErrorMessage(e)); }
            }} secondary={<Button variant="ghost" onClick={close}>{t("Cancel")}</Button>} />
          </div>
        ) : null}
      </Sheet>
    </Card>
  );
}

const IDLE = [5, 10, 15, 20, 30];
const ABSOLUTE = [1, 2, 4, 8, 12];

/** Admin, Sign in: how long a session lasts, and whether everyone needs two-step sign-in. */
export function SessionsCard() {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const edit = useCan()("manage_users");
  const q = useQuery({ queryKey: ["v2", "auth", fx, "session-policy"], queryFn: getSessionPolicy, retry: false });
  const [f, setF] = useState<SessionPolicy>({ idle_minutes: 30, absolute_hours: 12, mfa_required: false });
  const [busy, setBusy] = useState(false);
  useSync(q.data, setF);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await putSessionPolicy(f);
      toast(t("Session rules saved. They apply at each person's next request."), "good");
      void qc.invalidateQueries({ queryKey: ["v2", "auth"] });
    } catch (err) {
      toast(tx(apiErrorMessage(err)), "bad");
    } finally {
      setBusy(false);
    }
  };

  const lock = !edit ? t("Your role cannot change sign-in settings.") : undefined;
  return (
    <Card title={t("Sessions")} sub={t("How long someone stays signed in, and the second step")}>
      {q.isLoading ? <Skeleton lines={4} label={t("Loading the session rules")} />
        : q.isError ? <ErrorState heading={t("The session rules could not be loaded")} body={tx(apiErrorMessage(q.error))} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : (
          <form className="mx-col" onSubmit={save}>
            <Field label={t("Sign out after no activity")} hint={t("At most 30 minutes.")}>
              <Select value={String(f.idle_minutes)} disabled={!edit} title={lock} onChange={(e) => setF({ ...f, idle_minutes: Number(e.target.value) })}
                options={IDLE.map((m) => ({ value: String(m), label: t("{n} minutes", { n: m }) }))} />
            </Field>
            <Field label={t("Sign in again after")} hint={t("However active the person is. At most 12 hours.")}>
              <Select value={String(f.absolute_hours)} disabled={!edit} title={lock} onChange={(e) => setF({ ...f, absolute_hours: Number(e.target.value) })}
                options={ABSOLUTE.map((h) => ({ value: String(h), label: h === 1 ? t("1 hour") : t("{n} hours", { n: h }) }))} />
            </Field>
            <Toggle label={t("Everyone with a password needs two-step sign-in")} checked={f.mfa_required} disabled={!edit} title={lock} onChange={(v: boolean) => setF({ ...f, mfa_required: v })} />
            <p className="mx-muted">{t("Administrators always need it. People who use single sign-on get the second step from your identity provider. Approving a live write always asks the person to confirm it is them within the last five minutes.")}</p>
            {edit ? <div className="mx-links"><Button variant="primary" type="submit" disabled={busy} title={busy ? t("Working…") : t("Save these settings")}>{t("Save")}</Button></div> : null}
          </form>
        )}
    </Card>
  );
}
