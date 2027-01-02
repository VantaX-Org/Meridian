"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { t } from "@/lib/v2/i18n";
import { Button } from "../Button";
import "./mfa.css";

/** Six digits from the app, or a recovery code (ten letters and digits, a hyphen allowed). */
const TOTP_RE = /^\d{6}$/;
const RECOVERY_RE = /^[0-9a-f]{5}-?[0-9a-f]{5}$/i;

/**
 * The second step: one field for the code the authenticator app shows, with a switch to a recovery code. Used by
 * the sign-in challenge, the step-up sheet and the enrolment's confirm step. `onSubmit` resolves to an error sentence
 * to show under the field, or null when the code was accepted.
 */
export function CodeForm({ onSubmit, submitLabel, allowRecovery = true, busyLabel, secondary, autoFocus = true }: {
  onSubmit: (code: string) => Promise<string | null>;
  submitLabel: string;
  allowRecovery?: boolean;
  busyLabel?: string;
  secondary?: ReactNode;
  autoFocus?: boolean;
}) {
  const id = useId();
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (autoFocus) input.current?.focus(); }, [recovery, autoFocus]);

  const clean = code.trim().replace(/\s+/g, "");
  const valid = recovery ? RECOVERY_RE.test(clean) : TOTP_RE.test(clean);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!valid) {
      setError(recovery ? t("Type a recovery code: ten letters and digits.") : t("Type the six digits your app shows."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const why = await onSubmit(clean);
      if (why) {
        setError(why);
        setCode("");
        input.current?.focus();
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="mx-mfa" onSubmit={submit} noValidate>
      <div className="mx-field">
        <label className="mx-field-l" htmlFor={id}>{recovery ? t("Recovery code") : t("Code from your authenticator app")}</label>
        <input
          ref={input}
          id={id}
          className="mx-input mx-mfa-code"
          data-recovery={recovery ? "" : undefined}
          autoComplete={recovery ? "off" : "one-time-code"}
          inputMode={recovery ? "text" : "numeric"}
          maxLength={recovery ? 14 : 8}
          spellCheck={false}
          aria-invalid={error ? true : undefined}
          aria-describedby={`${id}-note`}
          readOnly={busy}
          value={code}
          onChange={(e) => { setCode(e.target.value); if (error) setError(null); }}
        />
        {error
          ? <span id={`${id}-note`} className="mx-field-e" role="alert">{error}</span>
          : <span id={`${id}-note`} className="mx-muted">{recovery ? t("Each recovery code works once.") : t("The code changes every 30 seconds.")}</span>}
      </div>
      <div className="mx-mfa-actions">
        <Button variant="primary" type="submit" disabled={busy} title={busy ? t("Wait for the last action to finish.") : undefined}>
          {busy ? (busyLabel ?? t("Checking…")) : submitLabel}
        </Button>
        {secondary}
      </div>
      {allowRecovery ? (
        <button type="button" className="mx-mfa-link" onClick={() => { setRecovery((v) => !v); setCode(""); setError(null); }}>
          {recovery ? t("Use the code from your app instead") : t("Lost your device? Use a recovery code")}
        </button>
      ) : null}
    </form>
  );
}

/** The password field of these flows: its error sits outside the label and is tied to the input (aria-describedby). */
export function MfaPassword({ value, onChange, error, busy, autoFocus }: { value: string; onChange: (v: string) => void; error?: string | null; busy?: boolean; autoFocus?: boolean }) {
  const id = useId();
  return (
    <div className="mx-field">
      <label className="mx-field-l" htmlFor={id}>{t("Password")}</label>
      <input id={id} className="mx-input" type="password" autoComplete="current-password" autoFocus={autoFocus} readOnly={busy} value={value}
        aria-invalid={error ? true : undefined} aria-describedby={error ? `${id}-e` : undefined} onChange={(e) => onChange(e.target.value)} />
      {error ? <span id={`${id}-e`} className="mx-field-e" role="alert">{error}</span> : null}
    </div>
  );
}
