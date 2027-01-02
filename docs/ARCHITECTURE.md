# Architecture Decision Record: Single-Customer Deployment, Tenant Isolation Enforced by Postgres

**Status:** ACCEPTED
**Decision Date:** 2026-04-15
**Revised:** 2027-01-02 (tenant isolation corrected: row-level security is enforced, not redundant)

---

## Context

Meridian is deployed as **one application instance per customer environment**. Each customer receives their own
Docker Compose stack (or Helm release) with:
- a dedicated FastAPI backend, Celery workers and beat
- a dedicated PostgreSQL database
- all SAP data, analysis results, reports and load payloads inside the customer's own infrastructure

This decision was made to:
1. Ensure **data residency** (SAP data never leaves customer premises; the control plane on Cloudflare receives a
   licence key and a machine fingerprint only)
2. Eliminate **shared compute** between customers
3. Support **air-gapped deployments** (customers with no external connectivity)

The first version of this record (2026-04-15) also said that tenant filtering was "historical" and that row-level
security was optional defence in depth. That was wrong then for the code's direction and is wrong
now; the section below replaces it.

---

## Decision

**One deployment serves one customer, and inside it every tenant-owned row is isolated by PostgreSQL row-level
security (RLS). RLS is the enforcement, not a backstop.**

### Tenant isolation

- **The schema is multi-tenant.** Every tenant-owned table carries `tenant_id`. A deployment has one customer but
  may hold several tenants (business units, a sandbox copy, a hosted model), so isolation is required, not optional.
- **RLS is enabled and forced.** Every table with `tenant_id` has `ENABLE ROW LEVEL SECURITY` with a policy of the
  form `tenant_id = current_setting('app.tenant_id', true)::uuid`, created in the migration that creates the table
  (for example `db/migrations/versions/254_s4_odata_load.py`), and `FORCE ROW LEVEL SECURITY` so the table owner is
  held too. Measured on 2027-01-02 at head 266 (`python3 scripts/diligence_counts.py --rls`): 286 of 286 tenant
  tables enabled, 285 forced. The one exception is `audit_chain_head`
  (`db/migrations/versions/175_audit_hash_chain.py`): the audit hash-chain trigger runs as the owner to move the
  head, and the app role holds SELECT on it only. The list is in `docs/diligence/generated/counts.json`.
- **The application cannot bypass it.** The API and workers connect as `meridian_app`, created
  `NOSUPERUSER NOBYPASSRLS` by `db/migrations/versions/040_meridian_app_role.py`; only migrations run as the owner
  role. A query that forgets a `WHERE tenant_id = ...` still sees only the current tenant's rows.
- **The tenant comes from a verified token.** `api/middleware/local_auth.py` verifies the token with the secret of
  the tenant its `tenant_id` claim names; `api/deps.py:get_db` sets `app.tenant_id` for the transaction
  (`SET LOCAL`), and the workers' shared engine (`workers/db.py`) resets it whenever a connection returns to the
  pool, so no borrower inherits another tenant.
- **Queries still name the tenant.** Application code filters on `tenant_id` as well (CLAUDE.md, principle 3), so
  a query plan uses the tenant indexes and a mistake fails twice, not silently.
- **Tested.** `tests/test_rls_conformance.py` fails the build when a model with `tenant_id` has no RLS-enabling
  migration; `tests/test_tenant_isolation_api_pg.py` proves a token for one tenant cannot read another's rows on a
  live database.

### One deployment per customer

1. **One database per deployment.** No database, cache or object store is shared between customers.
2. **One licence per customer**, issued by Meridian HQ (Cloudflare), which never receives SAP data.
3. **No multi-customer SaaS.** Meridian is a customer-hosted engine deployed many times, not a shared platform.

### Where data leaves the deployment

- **Towards SAP, by design.** Extraction reads from the customer's SAP systems. Loads and write-back send approved
  data to the customer's own SAP destinations (SuccessFactors, ECC and S/4HANA on-premise, S/4HANA Cloud, Ariba,
  Concur, Fieldglass); every live write is off by default and guarded. The stages, guards and code per destination
  are in [load/architecture.md](load/architecture.md); every hop is in
  [security/DATA_FLOW.md](security/DATA_FLOW.md).
- **Towards a model provider, only if configured.** See [security/DATA_FLOW.md](security/DATA_FLOW.md) and
  `docs/diligence/security.md` section 9.
- **Towards Meridian HQ.** The licence key and a machine fingerprint only.

### Architecture boundaries

```
┌────────────────────────────────────┐
│  Cloudflare (Meridian HQ Control)  │  Licence validation, billing
│         (never sees SAP data)      │
└────────────────────────────────────┘
             ↓ (licence key + machine fingerprint only)
┌──────────────────────────────────────────────────────────┐
│  Customer environment                                     │
│                                                           │
│  ┌────────────────────────────────────────────────────┐  │
│  │  Meridian deployment (one customer)                 │  │
│  │  FastAPI, Celery, Next.js, Redis, Garage            │  │
│  │  PostgreSQL: RLS on every tenant table              │  │
│  └───────────────┬────────────────────────────────────┘  │
│                  │ read (extract)  /  approved write (load)│
│  ┌───────────────▼────────────────────────────────────┐  │
│  │  The customer's SAP systems                         │  │
│  └────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────┘
```

---

## Alternatives considered

1. **Multi-customer SaaS platform** (rejected): SAP data would sit in a vendor-operated database, which many SAP
   customers cannot accept.
2. **Hybrid model** (rejected): some customers hosted, some on premises; doubles licensing, deployment and
   compliance work.
3. **Single-tenant schema without RLS** (rejected 2026; the first version of this record described it): it makes
   isolation depend on every query being written correctly, and it blocks business units, sandbox copies and a
   hosted model without a schema change.

---

## Consequences

### Positive

- **Data residency:** customers keep full control of their data.
- **Isolation in depth:** a missing filter in application code cannot leak another tenant's rows.
- **Room to grow:** several tenants in one deployment need no schema change.

### Negative

- **Every new tenant table needs its RLS migration**, held by `tests/test_rls_conformance.py`.
- **Every session must set `app.tenant_id`**; a session without it fails closed (an error or no rows, never another tenant's rows).
- **Centralised management** needs the separate Meridian HQ control plane.

---

## Deployment checklist

When deploying Meridian for a new customer:

- [ ] Generate the customer's Docker Compose stack (or Helm values)
- [ ] Provision a dedicated PostgreSQL database; confirm `meridian_app` has no BYPASSRLS (`docs/ops/rls-hardening.md`)
- [ ] Issue a licence key via Meridian HQ
- [ ] Deploy API, workers, beat and frontend
- [ ] Confirm SAP connectivity (RFC, OData, REST) with the read-only role (`docs/sap/authorisation-role-template.md`)
- [ ] Leave `MERIDIAN_LIVE_WRITEBACK_ENABLED` off until a load destination is agreed and its write user is set up
- [ ] Verify no data leaves for systems other than SAP and the licence worker (network policies)
- [ ] Set up the customer's backup and recovery
- [ ] Document air-gapped connectivity (if applicable)

---

## Related documentation

- [Deployment guide](deployment.md)
- [SAP connector guide](sap-connector.md)
- [Load layer architecture](load/architecture.md)
- [Data flow](security/DATA_FLOW.md)
- [Diligence: architecture](diligence/architecture.md)

---

## Revision history

| Date | Change |
|------|--------|
| 2026-04-15 | Initial ADR (single-tenant decision) |
| 2026-04-20 | Clarified multi-tenant vs multi-deployment distinction |
| 2027-01-02 | Tenant isolation corrected: RLS enabled on every tenant table and forced on all but one, enforced through a role without BYPASSRLS; load paths to SAP added; broken links fixed |
