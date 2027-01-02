---
title: Sessions, two-step sign-in and step-up
author: NXT Jidoku
---

# Sessions, two-step sign-in and step-up

Author: NXT Jidoku

This page describes how long a Meridian session lasts, how two-step sign-in (TOTP) works for accounts that sign in
with a password, and the step-up Meridian asks for before a live write to SAP is approved, sent or opened. It closes
finding M5 of the security review (session lifetime, MFA and step-up below OWASP ASVS 4.0.3 Level 2).

## Session lifetime

Each tenant has two limits, stored on `tenants` (migration 261) and edited on Admin, Sign in, Sessions
(`PUT /api/v1/auth/session-policy`, permission `manage_users`, with a step-up):

| Setting | Default | Allowed | Where it is enforced |
| --- | --- | --- | --- |
| `session_idle_minutes` | 30 | 5 to 30 | `api/middleware/local_auth.py` refuses a token whose last issue (`iat`) is older than the idle limit |
| `session_absolute_hours` | 12 | 1 to 12 | the same middleware refuses a token whose sign-in (`auth_time`) is older than the absolute limit |

A database CHECK constraint holds both ranges, so no code path can store a longer session. The token's own `exp` is the
earlier of the two limits (`create_access_token` in `api/services/local_auth.py`). `POST /api/v1/auth/refresh` issues a
new token with the same sign-in time, so refreshing never extends the absolute limit.

The browser renews the session only on the person's own activity: a click, a key, a scroll or a touch, at most once a
minute (`refreshForActivity` and `watchActivity` in `frontend/lib/api/client.ts`). Background polling never renews it,
so a page left open signs out at the idle limit. Server-side revocation is unchanged: `users.token_version` ends every
session of an account at once (sign-out everywhere, password change, MFA turned on, reset or turned off).

ASVS 4.0.3 V3.3.2 at Level 2 expects re-authentication after 12 hours or 30 minutes of inactivity. The defaults meet it
and a tenant can only shorten them.

## Two-step sign-in (TOTP)

Accounts that sign in with a password can add a second step: a six-digit code from an authenticator app, RFC 6238
TOTP with HMAC-SHA1, 30-second steps and one step of clock drift either way. It is implemented with the Python standard
library in `api/services/totp.py` and tested against the RFC 6238 appendix B and RFC 4226 appendix D vectors
(`tests/test_mfa_totp.py`). No new dependency was added. The QR code for enrolment is drawn by `api/services/qr.py`
(ISO/IEC 18004 byte mode, error correction M), also standard library only.

- Enrolment (`/api/v1/auth/mfa/enrol/start` and `/confirm`) asks for the password again, shows the secret and its QR
  code once, and turns MFA on only after the first correct code. The secret is stored sealed with the platform data
  key (`api/services/crypto.py`, re-sealed with every other secret on key rotation).
- Ten recovery codes are issued at enrolment and on request. Only their argon2id hashes are stored, the same hasher as
  passwords; each works once.
- A code is accepted once: the last accepted time step is stored (`users.mfa_last_step`) and a replay is refused.
- Wrong codes count towards the same lockout as wrong passwords and are written to the audit log
  (`auth.login_failed` with reason `wrong_mfa_code`).
- Sign-in with MFA is two requests: the password answers a five-minute challenge and no session; the code
  (`POST /api/v1/auth/mfa/verify`) starts the session. The session records how the person signed in (`amr`: `pwd`,
  `otp`, `sso`).

MFA is required for the administrator roles (`admin`, `platform_admin`) and, when a tenant turns on "Everyone with a
password needs two-step sign-in", for every password account. An account that must have it and has not set it up is
held to the enrolment screen: every other API call answers 403 with `code: mfa_enrolment_required`. An enrolled account
whose session was started without the code is refused with 401. Accounts that sign in with single sign-on rely on
their identity provider's MFA and are never asked for a Meridian code. An administrator can reset a person's MFA after
a lost device (`POST /api/v1/auth/mfa/reset/{user_id}`, with a step-up, audited); that ends the person's sessions.

The exact ASVS 4.0.3 requirement number that expects MFA at Level 2 is not cited here; it is unverified against a copy
of the standard.

## Step-up before a live write

Approving, sending or opening a live write to SAP needs a fresh proof of the person behind the session: a sign-in or a
step-up within the last five minutes (`api/services/step_up.py`, `STEP_UP_SECONDS = 300`). Otherwise the route answers
401 with the header `X-Meridian-Step-Up: required`, before anything is written.

- With MFA on, the step-up is the authenticator code (or a recovery code); with MFA off, the password
  (`POST /api/v1/auth/step-up`). Wrong answers count towards the lockout and are audited as `auth.step_up_failed`.
- A single sign-on session confirms at its identity provider: `/api/v1/auth/oidc/start?reauth=1` sends `prompt=login`
  and `max_age=0`, and the callback accepts the step-up only when the ID token's `auth_time` is within five minutes.
- An API key can never approve or send a live write: these routes answer 403 to a key.
- In the browser, the API client opens the step-up sheet when it meets the header and repeats the request once after
  the person confirms (`frontend/lib/api/client.ts`, `frontend/ui/kit/mfa/StepUpHost.tsx`). Cancel leaves the action
  failed with nothing sent.

The routes that carry the step-up are listed in `tests/test_step_up_routes.py`: every write-back approval, send, resume
and retry; the remediation batch and golden-record write-back approvals; change request approval and retry; the
migration load approval and every load (the load contract's `POST /api/v1/runs/{run_id}/load/{destination}/load`
and its deprecated aliases for S/4HANA Cloud, Ariba and Concur, Fieldglass; the staging tables, except a test run, and the Migration Cockpit file hand-off, which gives an approved file to SAP); the instance move live approval, live runs, deltas, resumes, retries, the undo approval and the live undo;
opening a production system to writes (closing it never needs one); the session policy; and an MFA reset. The same test
fails when a route reaches the live-write gate (`gate.admit`) without being on the list.

## Upgrade notes

- Migration 261 adds the session columns to `tenants` (defaults 30 minutes and 12 hours, MFA not required for
  everyone) and the MFA columns to `users`. It needs no data backfill.
- After the upgrade, every existing session older than the idle limit ends at its next request, and sessions older
  than 12 hours end: people sign in again once.
- Administrators who sign in with a password are held to the enrolment screen at their next sign-in until they set up
  two-step sign-in. Plan that with them before the upgrade. Administrators who use single sign-on are not affected.
- Scripts that approve or send live writes with an API key stop working (403): a person approves a live write.
- The step-up applies to every person, including the one who turned on live write-back. Approvals already given stay
  valid; only the next approve or send asks for the confirmation.

## What is not verified

- The QR encoder is checked by decoding its output with OpenCV's Aruco-based QR detector and by the fixed patterns of
  the standard, not on a phone camera in this build.
- The single sign-on step-up (`prompt=login`, `max_age=0`, `auth_time`) is tested against a stubbed identity provider,
  not a real one. Identity providers that ignore `max_age` or do not return `auth_time` cannot confirm a step-up;
  their users then see the refusal and can ask an administrator to give them a password with two-step sign-in.
