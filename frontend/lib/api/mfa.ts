import { v2Get, v2Send } from "./v2/client";

/** The tenant's session rules (api/routes/auth_mfa.py PolicyOut). */
export interface SessionPolicy { idle_minutes: number; absolute_hours: number; mfa_required: boolean }

/** GET /api/v1/auth/mfa: the caller's two-step sign-in and how they confirm a step-up. */
export interface MfaStatus {
  enrolled: boolean;
  enabled_at: string | null;
  /** This account must use two-step sign-in with a password (an administrator, or the tenant requires it). */
  required: boolean;
  /** False for a single sign-on session: the identity provider handles the second step. */
  available: boolean;
  recovery_codes_left: number;
  /** Epoch seconds until which this session may approve live writes without confirming again (0: it must confirm). */
  step_up_until: number;
  step_up_with: "code" | "password" | "sso";
  policy: SessionPolicy;
}

export interface EnrolStart { secret: string; otpauth_uri: string; qr: string[]; account: string }

export async function getMfaStatus(): Promise<MfaStatus> {
  return v2Get<MfaStatus>("/auth/mfa");
}

/** The password again; answers the secret and its QR code, shown once. */
export async function startMfaEnrolment(password: string): Promise<EnrolStart> {
  return v2Send<EnrolStart>("POST", "/auth/mfa/enrol/start", { password });
}

/** The first code from the app; answers ten recovery codes, shown once. Other sessions of the account end. */
export async function confirmMfaEnrolment(code: string): Promise<{ recovery_codes: string[]; enabled_at: string }> {
  return v2Send<{ recovery_codes: string[]; enabled_at: string }>("POST", "/auth/mfa/enrol/confirm", { code });
}

export async function newRecoveryCodes(code: string): Promise<string[]> {
  return (await v2Send<{ recovery_codes: string[] }>("POST", "/auth/mfa/recovery-codes", { code })).recovery_codes;
}

export async function disableMfa(password: string, code: string): Promise<void> {
  await v2Send("POST", "/auth/mfa/disable", { password, code });
}

/** Confirm it is you: the code once enrolled, else the password. Opens five minutes for live-write approvals. */
export async function stepUp(input: { password?: string; code?: string }): Promise<{ step_up_until: number }> {
  return v2Send<{ step_up_until: number }>("POST", "/auth/step-up", input);
}

export async function getSessionPolicy(): Promise<SessionPolicy> {
  return v2Get<SessionPolicy>("/auth/session-policy");
}

export async function putSessionPolicy(p: SessionPolicy): Promise<SessionPolicy> {
  return v2Send<SessionPolicy>("PUT", "/auth/session-policy", p);
}

/** An administrator clears another person's two-step sign-in (a lost device); their sessions end. */
export async function resetUserMfa(userId: string): Promise<void> {
  await v2Send("POST", `/auth/mfa/reset/${encodeURIComponent(userId)}`);
}

/** Where a single sign-on session goes to confirm at its identity provider, coming back to `next`. */
export function ssoStepUpHref(next: string): string {
  return `/api/v1/auth/oidc/start?reauth=1&next=${encodeURIComponent(next)}`;
}
