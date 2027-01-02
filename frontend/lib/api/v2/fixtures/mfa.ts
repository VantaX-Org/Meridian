/** Fixture answers for two-step sign-in, step-up and the tenant's session rules (api/routes/auth_mfa.py). */
import type { MfaStatus, SessionPolicy } from "@/lib/api/mfa";

export const NONE_MFA = Symbol("none-mfa");

let policy: SessionPolicy = { idle_minutes: 30, absolute_hours: 12, mfa_required: false };
let enrolled = false;
let codesLeft = 10;
let stepUpUntil = 0;
const now = () => Math.floor(Date.now() / 1000);
/** A fixed RFC 4648 base32 key, drawn as the QR code below. Never a real account. */
const SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";
/** A small fixed pattern with the three finder squares, enough to show the layout in fixture mode; not a scannable code. */
const QR = (() => {
  const n = 25;
  const rows: string[] = [];
  for (let y = 0; y < n; y++) {
    let r = "";
    for (let x = 0; x < n; x++) {
      const finder = (ox: number, oy: number) => {
        const dx = x - ox, dy = y - oy;
        if (dx < 0 || dy < 0 || dx > 6 || dy > 6) return null;
        return dx === 0 || dy === 0 || dx === 6 || dy === 6 || (dx >= 2 && dx <= 4 && dy >= 2 && dy <= 4);
      };
      const f = finder(0, 0) ?? finder(n - 7, 0) ?? finder(0, n - 7);
      r += (f ?? ((x * 7 + y * 13) % 5 < 2)) ? "1" : "0";
    }
    rows.push(r);
  }
  return rows;
})();
const RECOVERY = ["3f9a1-c07d2", "8be44-19a0c", "52d7e-a6b31", "c0f18-7e925", "a4b63-0d8f7", "19ce2-b5a40", "e7d05-4c3b9", "6a2f1-d8e03", "b3c97-21f6a", "0e58d-9a7c4"];

export const resetMfaFixture = () => {
  policy = { idle_minutes: 30, absolute_hours: 12, mfa_required: false };
  enrolled = false;
  codesLeft = 10;
  stepUpUntil = 0;
};

const status = (): MfaStatus => ({
  enrolled,
  enabled_at: enrolled ? new Date().toISOString() : null,
  required: policy.mfa_required,
  available: true,
  recovery_codes_left: enrolled ? codesLeft : 0,
  step_up_until: stepUpUntil > now() ? stepUpUntil : 0,
  step_up_with: enrolled ? "code" : "password",
  policy,
});

export function mfaRead(path: string): unknown {
  if (path === "/auth/mfa") return status();
  if (path === "/auth/session-policy") return policy;
  return NONE_MFA;
}

export function mfaWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && path === "/auth/mfa/enrol/start") return { secret: SECRET, otpauth_uri: `otpauth://totp/Meridian:demo?secret=${SECRET}&issuer=Meridian`, qr: QR, account: "demo" };
  if (method === "POST" && path === "/auth/mfa/enrol/confirm") { enrolled = true; codesLeft = 10; stepUpUntil = now() + 300; return { recovery_codes: RECOVERY, enabled_at: new Date().toISOString() }; }
  if (method === "POST" && path === "/auth/mfa/recovery-codes") { codesLeft = 10; return { recovery_codes: RECOVERY }; }
  if (method === "POST" && path === "/auth/mfa/disable") { enrolled = false; return { ok: true }; }
  if (method === "POST" && path === "/auth/step-up") { stepUpUntil = now() + 300; return { step_up_until: stepUpUntil, token: "" }; }
  if (method === "PUT" && path === "/auth/session-policy") { policy = { ...policy, ...(body as Partial<SessionPolicy>) }; return policy; }
  if (method === "POST" && /^\/auth\/mfa\/reset\/[^/]+$/.test(path)) return { ok: true };
  return NONE_MFA;
}
