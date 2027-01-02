"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/context/auth-context";
import { watchActivity } from "@/lib/api/client";
import { t } from "@/lib/v2/i18n";
import { ErrorState } from "@/ui/kit";
import { MfaEnrol } from "@/ui/kit/mfa/MfaEnrol";
import { Standalone } from "@/ui/kit/Standalone";
import { AuthFrame, AuthNote, PasswordField } from "./AuthFrame";
import { MIN_PASSWORD_LENGTH } from "./SetPassword";

/** How long the session check may take before the wait becomes an error with Retry. */
export const STUCK_MS = 15_000;

/** "Loading Meridian" while the session is checked; a check that never answers becomes an error with Retry. */
function SessionLoading({ onRetry }: { onRetry: () => void }) {
  const [stuck, setStuck] = useState(false);
  useEffect(() => {
    const id = window.setTimeout(() => setStuck(true), STUCK_MS);
    return () => window.clearTimeout(id);
  }, []);
  return (
    <div className="mx-auth-wait">
      {stuck ? (
        <div className="mx-auth-col">
          <ErrorState heading={t("This is taking longer than expected. The server has not answered the session check. Retry, or check that the API is running.")} retryLabel={t("Retry")} onRetry={onRetry} />
        </div>
      ) : (
        // The server renders in English; the browser may already hold a saved language, so the first paint may differ.
        <span role="status" aria-busy="true" aria-label={t("Loading Meridian")} suppressHydrationWarning>
          {t("Loading Meridian")}
        </span>
      )}
    </div>
  );
}

/**
 * The gate of the signed-in interface: signed-out users go to /sign-in, and an account that still has its seeded
 * password changes it first. A session check that fails because the server is down (5xx, network) shows an error
 * with Retry and never signs out.
 */
export function AuthGuard({ children }: { children: React.ReactNode }) {
  const { user, isLoading, mustChangePassword, mfaEnrolmentRequired, error, retry } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!isLoading && !user && !error) router.push("/sign-in");
  }, [isLoading, user, error, router]);

  // The idle limit counts from the last renewal: the person's own activity renews the session (lib/api/client.ts).
  useEffect(() => (user ? watchActivity() : undefined), [user]);

  // Each retry remounts the loading screen, so its timeout starts again.
  const [tries, setTries] = useState(0);

  // Outside the shell, so these carry their own root (tokens, language, tenant accent).
  if (user && mustChangePassword) return <Standalone><ForcePasswordChange /></Standalone>;
  if (user && mfaEnrolmentRequired) return <Standalone><ForceMfaEnrol /></Standalone>;
  if (isLoading) return <SessionLoading key={tries} onRetry={() => { setTries((n) => n + 1); retry(); }} />;
  if (!user && error) {
    return (
      <div className="mx-auth-wait">
        <div className="mx-auth-col">
          <ErrorState heading={t("Could not check your session: {error}", { error })} retryLabel={t("Retry")} onRetry={retry} />
        </div>
      </div>
    );
  }
  if (!user) return null;
  return <>{children}</>;
}

/**
 * Shown instead of everything else while the account has a password someone else set: the seeded one, or one an
 * admin set or reset (`must_change_password`). The user cannot go anywhere until they set a new one; Sign out is
 * there for someone who arrived here by mistake.
 */
export function ForcePasswordChange() {
  const { changePassword, logout, user } = useAuth();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (newPassword !== confirm) return setError(t("The new password and its confirmation do not match."));
    if (newPassword.length < MIN_PASSWORD_LENGTH) return setError(t("Use at least {min} characters", { min: MIN_PASSWORD_LENGTH }));
    if (newPassword === currentPassword) return setError(t("The new password must differ from the current one."));
    setSubmitting(true);
    try {
      await changePassword(currentPassword, newPassword);
    } catch (err: unknown) {
      const res = (err as { response?: { status?: number; data?: { detail?: string } } })?.response;
      setError(res?.status === 429 ? t("Too many password changes. Wait a minute, then try again.") : res?.data?.detail || t("The password could not be changed. Try again."));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthFrame title={t("Change your password to continue")} lead={t("You are signed in as {email}. This password was set for you, by setup or by an admin. Choose your own to use Meridian.", { email: user?.email ?? "" })}>
      <form className="mx-auth-form" onSubmit={onSubmit} noValidate>
        {error ? <AuthNote tone="danger">{error}</AuthNote> : null}
        <PasswordField label={t("Current password")} value={currentPassword} onChange={setCurrentPassword} autoComplete="current-password" />
        <PasswordField label={t("New password")} value={newPassword} onChange={setNewPassword} autoComplete="new-password" hint={t("At least {min} characters.", { min: MIN_PASSWORD_LENGTH })} />
        <PasswordField label={t("Confirm new password")} value={confirm} onChange={setConfirm} autoComplete="new-password" />
        <div className="mx-auth-row">
          <button type="submit" className="mx-btn" data-variant="primary" disabled={submitting} title={submitting ? t("Wait for the last action to finish.") : undefined}>
            {submitting ? t("Saving…") : t("Change password")}
          </button>
          <button type="button" className="mx-btn" data-variant="secondary" onClick={logout}>
            {t("Sign out")}
          </button>
        </div>
      </form>
    </AuthFrame>
  );
}

/**
 * Shown instead of everything else while the account must set up two-step sign-in and has not (an administrator, or
 * the organisation requires it for everyone). The server refuses every other call with 403 until it is done
 * (api/middleware/local_auth.py); Sign out is there for someone who cannot finish now.
 */
export function ForceMfaEnrol() {
  const { completeMfaEnrolment, logout, user } = useAuth();
  return (
    <AuthFrame title={t("Set up two-step sign-in to continue")} lead={t("You are signed in as {email}. Your role or your organisation requires a code from an authenticator app as well as your password.", { email: user?.email ?? "" })}>
      <MfaEnrol onDone={completeMfaEnrolment} onCancel={logout} />
    </AuthFrame>
  );
}
