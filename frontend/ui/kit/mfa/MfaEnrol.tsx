"use client";

import { useState } from "react";
import { confirmMfaEnrolment, startMfaEnrolment, type EnrolStart } from "@/lib/api/mfa";
import { apiErrorMessage } from "@/lib/error";
import { t, tx } from "@/lib/v2/i18n";
import { Button } from "../Button";
import { CodeForm, MfaPassword } from "./CodeForm";
import { QrCode } from "./QrCode";
import "./mfa.css";

type Step = "password" | "scan" | "codes";

/** The secret in groups of four, as authenticator apps show a key typed by hand. */
const grouped = (s: string) => s.replace(/(.{4})/g, "$1 ").trim();

/**
 * Set up two-step sign-in, in three steps: the password again, scan the QR code (or type the key) and type the first
 * code, then keep the ten recovery codes. The secret and the recovery codes are shown once and never again; only the
 * last step can end the flow, and only once the person says the codes are kept.
 */
export function MfaEnrol({ onDone, onCancel }: { onDone: () => void; onCancel?: () => void }) {
  const [step, setStep] = useState<Step>("password");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [start, setStart] = useState<EnrolStart | null>(null);
  const [codes, setCodes] = useState<string[]>([]);
  const [kept, setKept] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);

  const steps: [Step, string][] = [["password", t("Confirm your password")], ["scan", t("Add Meridian to your app")], ["codes", t("Keep your recovery codes")]];

  const begin = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) return setError(t("Enter your password"));
    setBusy(true);
    setError(null);
    try {
      setStart(await startMfaEnrolment(password));
      setPassword("");
      setStep("scan");
    } catch (err) {
      setError(tx(apiErrorMessage(err)));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async (code: string): Promise<string | null> => {
    try {
      const r = await confirmMfaEnrolment(code);
      setCodes(r.recovery_codes);
      setStart(null); // the secret is not kept on the page once it is set up
      setStep("codes");
      return null;
    } catch (err) {
      return tx(apiErrorMessage(err));
    }
  };

  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(what);
    } catch {
      setCopied(null);
    }
  };

  const download = () => {
    const body = [t("Meridian recovery codes"), "", ...codes, "", t("Each recovery code works once.")].join("\n");
    const url = URL.createObjectURL(new Blob([body], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "meridian-recovery-codes.txt"; // i18n-ignore: a file name
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="mx-mfa">
      <ol className="mx-mfa-steps" aria-label={t("Steps")}>
        {steps.map(([key, label], i) => (
          <li key={key} aria-current={key === step ? "step" : undefined}>{t("{n}. {label}", { n: i + 1, label })}</li>
        ))}
      </ol>

      {step === "password" ? (
        <form className="mx-mfa" onSubmit={begin} noValidate>
          <p className="mx-mfa-lead">{t("Two-step sign-in asks for a code from an app on your phone each time you sign in with your password. Any authenticator app works.")}</p>
          <MfaPassword value={password} onChange={(v) => { setPassword(v); if (error) setError(null); }} error={error} busy={busy} autoFocus />
          <div className="mx-mfa-actions">
            <Button variant="primary" type="submit" disabled={busy} title={busy ? t("Wait for the last action to finish.") : undefined}>{busy ? t("Checking…") : t("Continue")}</Button>
            {onCancel ? <Button variant="ghost" onClick={onCancel}>{t("Cancel")}</Button> : null}
          </div>
        </form>
      ) : null}

      {step === "scan" && start ? (
        <>
          <p className="mx-mfa-lead">{t("Scan this code with your authenticator app, then type the six digits it shows.")}</p>
          <div className="mx-mfa-scan">
            <QrCode rows={start.qr} label={t("QR code to add Meridian for {account} to your authenticator app", { account: start.account })} />
            <div className="mx-mfa">
              <p className="mx-mfa-note">{t("Cannot scan? Type this key into the app instead. It is shown only now.")}</p>
              <p className="mx-mfa-secret" aria-label={t("Setup key")}>{grouped(start.secret)}</p>
              <div className="mx-mfa-actions">
                <Button variant="secondary" onClick={() => void copy(start.secret, "key")}>{copied === "key" ? t("Copied") : t("Copy the key")}</Button>
              </div>
              <p className="mx-mfa-note">{t("Account: {account}", { account: start.account })}</p>
            </div>
          </div>
          <CodeForm onSubmit={confirm} submitLabel={t("Turn on two-step sign-in")} allowRecovery={false} autoFocus={false}
            secondary={onCancel ? <Button variant="ghost" onClick={onCancel}>{t("Cancel")}</Button> : undefined} />
        </>
      ) : null}

      {step === "codes" ? (
        <>
          <p className="mx-mfa-lead">{t("Two-step sign-in is on. Keep these recovery codes somewhere safe, away from your phone. Each one signs you in once if you lose your device. They are shown only now.")}</p>
          <ul className="mx-mfa-codes" aria-label={t("Recovery codes")}>
            {codes.map((c) => <li key={c}>{c}</li>)}
          </ul>
          <div className="mx-mfa-actions">
            <Button variant="secondary" onClick={() => void copy(codes.join("\n"), "codes")}>{copied === "codes" ? t("Copied") : t("Copy the codes")}</Button>
            <Button variant="secondary" onClick={download}>{t("Download as a text file")}</Button>
          </div>
          <label className="mx-toggle">
            <input type="checkbox" checked={kept} onChange={(e) => setKept(e.target.checked)} />
            <span>{t("I have kept my recovery codes")}</span>
          </label>
          <div className="mx-mfa-actions">
            <Button variant="primary" disabled={!kept} title={kept ? undefined : t("Keep the codes first.")} onClick={onDone}>{t("Done")}</Button>
          </div>
        </>
      ) : null}
    </div>
  );
}
