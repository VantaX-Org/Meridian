"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { onStepUpRequired } from "@/lib/api/client";
import { getMfaStatus, ssoStepUpHref, stepUp, type MfaStatus } from "@/lib/api/mfa";
import { apiErrorMessage } from "@/lib/error";
import { t, tx } from "@/lib/v2/i18n";
import { Button } from "../Button";
import { Sheet } from "../Sheet";
import { ErrorState, Skeleton } from "../states";
import { CodeForm, MfaPassword } from "./CodeForm";
import "./mfa.css";

export type StepUpLoad = { state: "loading" } | { state: "error"; message: string } | { state: "ready"; status: MfaStatus };

/**
 * The step-up sheet, mounted once in the signed-in shell. When an approval of a live write (or another guarded change)
 * answers that the person must confirm it is them, the API client asks this sheet (lib/api/client.ts,
 * onStepUpRequired); the person types their authenticator code, or their password when two-step sign-in is off, or
 * goes to their organisation's sign-in for a single sign-on session. On success the client repeats the request; on
 * Cancel the action fails in place with nothing sent.
 */
export function StepUpHost() {
  const [open, setOpen] = useState(false);
  const [load, setLoad] = useState<StepUpLoad>({ state: "loading" });
  const resolver = useRef<((ok: boolean) => void) | null>(null);

  const fetchStatus = useCallback(() => {
    setLoad({ state: "loading" });
    getMfaStatus()
      .then((status) => setLoad({ state: "ready", status }))
      .catch((e: unknown) => setLoad({ state: "error", message: tx(apiErrorMessage(e)) }));
  }, []);

  useEffect(() => onStepUpRequired(() => new Promise<boolean>((resolve) => {
    resolver.current = resolve;
    setOpen(true);
    fetchStatus();
  })), [fetchStatus]);

  const finish = useCallback((ok: boolean) => {
    setOpen(false);
    resolver.current?.(ok);
    resolver.current = null;
  }, []);

  return (
    <Sheet open={open} onClose={() => finish(false)} label={t("Confirm it is you")} closeLabel={t("Cancel")}>
      <StepUpBody load={load} onRetry={fetchStatus} onDone={() => finish(true)} onCancel={() => finish(false)} />
    </Sheet>
  );
}

/** The sheet's body in each state: loading, could not load, and the three ways to confirm. Exported for the tests and the kit gallery. */
export function StepUpBody({ load, onRetry, onDone, onCancel }: { load: StepUpLoad; onRetry: () => void; onDone: () => void; onCancel: () => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const head = (
    <>
      <h2 className="mx-card-t">{t("Confirm it is you")}</h2>
      <p className="mx-mfa-lead">{t("Approving a live write to SAP needs a fresh confirmation. It lasts five minutes, then Meridian asks again.")}</p>
    </>
  );
  if (load.state === "loading") return <div className="mx-mfa">{head}<Skeleton lines={3} label={t("Loading how you confirm")} /></div>;
  if (load.state === "error") {
    return <div className="mx-mfa">{head}<ErrorState heading={t("Meridian could not check how you confirm.")} body={load.message} retryLabel={t("Try again")} onRetry={onRetry} /></div>;
  }
  const how = load.status.step_up_with;

  const viaCode = async (code: string): Promise<string | null> => {
    try {
      await stepUp({ code });
      onDone();
      return null;
    } catch (e) {
      return tx(apiErrorMessage(e));
    }
  };

  const viaPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) return setError(t("Enter your password"));
    setBusy(true);
    setError(null);
    try {
      await stepUp({ password });
      setPassword("");
      onDone();
    } catch (err) {
      setError(tx(apiErrorMessage(err)));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-mfa">
      {head}
      {how === "code" ? (
        <CodeForm onSubmit={viaCode} submitLabel={t("Confirm")} secondary={<Button variant="ghost" onClick={onCancel}>{t("Cancel")}</Button>} />
      ) : how === "password" ? (
        <form className="mx-mfa" onSubmit={viaPassword} noValidate>
          <MfaPassword value={password} onChange={(v) => { setPassword(v); if (error) setError(null); }} error={error} busy={busy} autoFocus />
          <div className="mx-mfa-actions">
            <Button variant="primary" type="submit" disabled={busy} title={busy ? t("Wait for the last action to finish.") : undefined}>{busy ? t("Checking…") : t("Confirm")}</Button>
            <Button variant="ghost" onClick={onCancel}>{t("Cancel")}</Button>
          </div>
          <p className="mx-mfa-note">{t("Turn on two-step sign-in under Me to confirm with a code instead.")}</p>
        </form>
      ) : (
        <>
          <p className="mx-mfa-note">{t("Your organisation's sign-in confirms it. You come back to this page; press the approval again.")}</p>
          <div className="mx-mfa-actions">
            {/* a full page load: the identity provider is another site, not a route of this app */}
            <a className="mx-btn" data-variant="primary" href={ssoStepUpHref(typeof window === "undefined" ? "/" : window.location.pathname + window.location.search)}>{t("Confirm with your organisation's sign-in")}</a>
            <Button variant="ghost" onClick={onCancel}>{t("Cancel")}</Button>
          </div>
        </>
      )}
    </div>
  );
}
