"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "@/context/auth-context";
import { AuthField, AuthFrame, AuthNote, PasswordField } from "@/ui/auth/AuthFrame";
import { safeNext, ssoErrorSentence, ssoStartHref, takeSsoSession } from "@/ui/auth/sso";
import { getOidcPublicConfig, type OidcPublicConfig } from "@/lib/api/sso";
import { t } from "@/lib/v2/i18n";
import { CodeForm } from "@/ui/kit/mfa/CodeForm";
import { useDocumentAccent, useTenantTheme } from "@/lib/v2/theme";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

type LoginError = { title: string; detail?: string };

function describeError(err: unknown): LoginError {
  const axiosErr = err as { response?: { status?: number; data?: { detail?: string } } };
  const status = axiosErr.response?.status;
  const detail = axiosErr.response?.data?.detail;
  if (status === 401) return { title: t("Email or password is wrong."), detail: detail ?? t("Check your email and password and try again.") };
  if (status === 429) return { title: t("Too many attempts. Wait a minute and try again.") };
  if (status === undefined || status >= 500) return { title: t("Meridian could not be reached. Check that the server is running.") };
  return { title: detail || t("Sign-in failed.") };
}

export default function SignInPage() {
  const router = useRouter();
  const { login, verifyMfa } = useAuth();
  // Two-step sign-in: the password was right, the server answered a challenge for the code (five minutes).
  const [challenge, setChallenge] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [error, setError] = useState<LoginError | null>(null);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState("");
  // Single sign-on (null until /auth/oidc/config answers; a failure leaves the password form as the only way in).
  const [sso, setSso] = useState<OidcPublicConfig | null>(null);
  const [ssoError, setSsoError] = useState<string | null>(null);
  const [adminForm, setAdminForm] = useState(false);
  const [next, setNext] = useState<string | null>(null);
  const noticeRef = useRef<HTMLDivElement>(null);
  // The tenant's look (GET /theme, public): its logo and name above the form (AuthFrame), its accent on the page.
  useDocumentAccent(useTenantTheme());

  useEffect(() => {
    // Back from the identity provider: the callback leaves the session token in the URL fragment.
    const landed = takeSsoSession();
    if (landed) {
      window.location.replace(landed);
      return;
    }
    const query = new URLSearchParams(window.location.search);
    setSsoError(ssoErrorSentence(query.get("sso_error")));
    setNext(query.get("next"));
    // Back from setting a password whose automatic sign-in was refused: the email is already known.
    const known = query.get("email");
    if (known && EMAIL_RE.test(known)) setEmail(known);
    if (query.get("reset") === "1") setNotice(t("Password updated. Sign in with the new password."));
    else if (query.get("invited") === "1") setNotice(t("Password set. Sign in to finish joining."));
    let live = true;
    getOidcPublicConfig().then((c) => { if (live) setSso(c); }).catch(() => undefined);
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (error) noticeRef.current?.focus();
  }, [error]);

  useEffect(() => {
    if (!error) return;
    const clear = (e: KeyboardEvent) => { if (e.key === "Escape") setError(null); };
    window.addEventListener("keydown", clear);
    return () => window.removeEventListener("keydown", clear);
  }, [error]);

  const invalid = !EMAIL_RE.test(email.trim()) || !password;
  const emailError = attempted && !EMAIL_RE.test(email.trim()) ? t("Enter your work email") : undefined;
  const passwordError = attempted && !password ? t("Enter your password") : undefined;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setAttempted(true);
    setError(null);
    if (invalid) return;
    setLoading(true);
    try {
      const result = await login(email, password);
      if ("challenge" in result) {
        setChallenge(result.challenge);
        setPassword("");
        return;
      }
      // The landscape shapes itself for the role (its next-step button) once /me/permissions has loaded.
      router.push(safeNext(new URLSearchParams(window.location.search).get("next")));
    } catch (err: unknown) {
      setError(describeError(err));
    } finally {
      setLoading(false);
    }
  };

  const showForm = !sso?.enforce || adminForm;

  const submitCode = async (code: string): Promise<string | null> => {
    try {
      await verifyMfa(challenge ?? "", code);
      router.push(safeNext(new URLSearchParams(window.location.search).get("next")));
      return null;
    } catch (err: unknown) {
      const res = (err as { response?: { status?: number; headers?: Record<string, unknown> } }).response;
      const status = res?.status;
      if (status === 401 && res?.headers?.["x-meridian-mfa"] === "challenge_expired") {
        // The challenge ran out (five minutes): back to the password.
        setChallenge(null);
        setError({ title: t("That took too long. Sign in again.") });
        return null;
      }
      if (status === 401) return t("That code is wrong or already used. Try the next one.");
      if (status === 429) return t("Too many attempts. Wait a minute and try again.");
      return describeError(err).title;
    }
  };

  if (challenge) {
    return (
      <AuthFrame title={t("Two-step sign-in")} lead={t("Open your authenticator app and type the code it shows for Meridian.")}>
        <CodeForm onSubmit={submitCode} submitLabel={t("Sign in")} busyLabel={t("Signing in…")} />
        <button type="button" className="mx-auth-link" onClick={() => { setChallenge(null); setError(null); }}>
          {t("Use a different account")}
        </button>
      </AuthFrame>
    );
  }

  return (
    <AuthFrame title={t("Sign in")} lead={t("You will see the objects assigned to you.")}>
      {ssoError ? <AuthNote tone="danger">{ssoError}</AuthNote> : null}
      {sso?.enabled ? (
        <a className="mx-btn" data-variant="secondary" data-wide="" href={ssoStartHref(next)}>
          {t("Continue with {provider}", { provider: sso.display_name ?? t("single sign-on") })}
        </a>
      ) : null}
      {sso?.enabled && showForm ? <p className="mx-auth-meta">{t("Or use your email and password")}</p> : null}
      {showForm ? (
        <form className="mx-auth-form" onSubmit={handleSubmit} noValidate>
          {notice && !error ? <AuthNote tone="info">{notice}</AuthNote> : null}
          {error ? (
            <AuthNote ref={noticeRef} focusable tone="danger" title={error.title}>
              {error.detail}
            </AuthNote>
          ) : null}
          <AuthField label={t("Work email")} error={emailError}>
            {(p) => (
              <input {...p} className="mx-input" type="email" required autoComplete="username" inputMode="email" autoFocus readOnly={loading} placeholder={t("you@company.com")} value={email} onChange={(e) => setEmail(e.target.value)} />
            )}
          </AuthField>
          <PasswordField label={t("Password")} value={password} onChange={setPassword} autoComplete="current-password" error={passwordError} readOnly={loading} />
          <Link className="mx-auth-link" href="/forgot-password">{t("Forgot password?")}</Link>
          <button type="submit" className="mx-btn" data-variant="primary" data-wide="" disabled={loading} title={loading ? t("Wait for the last action to finish.") : undefined}>
            {loading ? t("Signing in…") : t("Sign in")}
          </button>
        </form>
      ) : (
        <button type="button" className="mx-auth-link" onClick={() => setAdminForm(true)}>
          {t("Administrator sign-in")}
        </button>
      )}
    </AuthFrame>
  );
}
