# NXT Meridian control map: SOC 2 and ISO/IEC 27001

Status: working evidence map, not an attestation.

NXT Meridian holds no SOC 2 report and no ISO/IEC 27001 certificate. No external audit has been performed. This
document maps control themes to code, configuration, tests and documents that exist in this repository, and lists
gaps. Every path below was checked to exist when this file was written. Re-check before quoting it to a customer.

## 1. Control map

| Theme | SOC 2 criteria | ISO 27001:2022 Annex A | Evidence in repo | Test evidence |
|---|---|---|---|---|
| Authentication, password storage | CC6.1 | A.5.15, A.8.5 | `api/services/local_auth.py` (argon2id, lockout) | `tests/test_auth_lockout_pg.py` |
| Federated sign-in (OIDC, PKCE) | CC6.1 | A.5.16, A.8.5 | `api/routes/auth_oidc.py`, `api/services/oidc.py` | none dedicated; gap |
| User provisioning (SCIM 2.0) | CC6.2, CC6.3 | A.5.16, A.5.18 | `api/routes/scim.py` | none dedicated; gap |
| Authorisation (RBAC) | CC6.1, CC6.3 | A.5.15, A.8.3 | `api/services/rbac.py` | `tests/test_rbac_escalation_pg.py` |
| Tenant isolation (Postgres RLS) | CC6.1, C1.1 | A.8.3, A.8.31 | `api/middleware/tenant.py`, `docs/ops/rls-hardening.md` | `tests/test_tenant_isolation_api_pg.py`, `.github/workflows/rls-tests.yml` |
| API keys | CC6.1 | A.5.17 | `api/services/api_keys.py` | `tests/test_api_keys_pg.py` |
| Session cookie and CSRF | CC6.1, CC6.7 | A.8.5 | cookie and CSRF code in `api/` auth routes | `tests/test_session_cookie_csrf_pg.py` |
| Tamper-evident audit log | CC7.2, CC7.3 | A.8.15, A.8.16 | migration `db/migrations/versions/175_audit_hash_chain.py`, `api/services/audit_chain.py`, `api/routes/audit.py` (`/audit/verify`, export), `scripts/verify_audit_export.py` | `tests/test_audit_chain.py`, `tests/test_audit_export.py`, `tests/test_security_hardening.py` |
| Log hygiene (secret and PII masking) | CC6.1, C1.1, P4.1 | A.8.11, A.8.15 | `api/utils/log_masking.py`, wired in `api/utils/structured_logging.py` | `tests/test_security_hardening.py` |
| Transport and browser headers | CC6.6, CC6.7 | A.8.20, A.8.26 | `SecurityHeadersMiddleware` in `api/main.py` (CSP, HSTS over https); nginx `docker/nginx/meridian.conf` | `tests/test_security_hardening.py` (HSTS) |
| Rate limiting | CC6.6, A1.1 | A.8.6, A.8.20 | `api/services/rate_limiter.py` (Redis fixed window) | `tests/test_security.py` |
| Credential encryption at rest | CC6.1, C1.1 | A.8.24 | `scripts/rotate-credential-key.py` | see rotation script |
| Data subject requests, erasure | P5.1, P5.2, P7.1 | A.5.34, A.8.10 | `api/routes/subject_requests.py`, `api/services/purge.py` | `tests/test_pii_redaction.py` |
| Retention | C1.2, P4.2 | A.8.10 | `api/services/retention.py`, `api/routes/retention.py` | none dedicated |
| Backup and recovery | A1.2, A1.3 | A.8.13, A.8.14 | `scripts/backup.sh`, `docs/ops/backup-restore.md` | not automated |
| Vulnerability management, SBOM | CC7.1 | A.8.8, A.8.28 | `docs/diligence/sbom/python.cdx.json` (from `scripts/diligence_audit.sh`), `.github/workflows/security-scan.yml`, `.github/workflows/image-scan.yml`, `.github/workflows/dependency-audit.yml` | CI runs |
| Threat modelling, pen test | CC3.2, CC4.1 | A.5.7, A.8.29 | `docs/security/THREAT_MODEL.md`, `docs/security/pentest-scope.md` (scope only) | none |
| Disclosure policy | CC2.3 | A.5.5, A.6.8 | `SECURITY.md` | n/a |
| Privacy contract | P1.1 | A.5.34 | `docs/legal/DPA.md` | n/a |
| Software update integrity | CC8.1 | A.8.32 | `updater/main.py` | none dedicated |

## 2. Settings audit (headers, rate limits, sessions)

- Headers: `SecurityHeadersMiddleware` sets CSP and related headers. This change adds Strict-Transport-Security
  (`max-age=31536000; includeSubDomains`) at the API layer when the request is https (direct or `x-forwarded-proto`).
  nginx already sets HSTS behind its `##HTTPS##` marker.
- Rate limits: Redis fixed window. Fixed windows allow a burst of up to twice the limit across a window boundary.
  The limiter fails open if Redis is unreachable.
- Session: JWT lifetime 24 h, 7-day absolute session cap, cookie SameSite=Lax, CSRF protection (see test above).

## 3. Honest gaps

1. No SOC 2 report, no ISO 27001 certificate, no external audit. A Type I readiness assessment has not started.
2. No SAML. OIDC and SCIM only.
3. API keys have no default expiry.
4. Rate limiter fails open when Redis is down.
5. `scripts/backup.sh` stores `.env` in clear unless `--encrypt` is used.
6. Celery workers do not call `configure_logging`, so worker logs are not masked. Masking applies to the API process.
7. Audit chain: the database owner role can rewrite the whole chain and recompute hashes. `/audit/verify` proves
   internal consistency, not authenticity. An off-box anchor of the chain head (WORM bucket or signed export) is
   needed to detect owner-level tampering.
8. `scripts/verify_audit_export.py` checks links only (`prev_hash` equals prior `row_hash`, gaps reported). It does
   not recompute row hashes. Use `/audit/verify` for that.
9. OIDC and SCIM have no dedicated automated tests.
10. Backup restore is documented but not tested in CI.
11. Masking is regex based. Unusual secret formats and free-text PII (names, addresses) are not caught.

## 4. Not claimed

No claim is made about availability SLAs, penetration test results, or certification status. The pen test document
is a scope only.
