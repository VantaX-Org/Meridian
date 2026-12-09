# Handover checklist

This page lists what the support team needs before it takes over Meridian: access, knowledge-transfer sessions and sign-off. The detailed training plan, with shadow and reverse-shadow tasks, is [knowledge-transfer-plan.md](knowledge-transfer-plan.md). The exit criteria and the formal sign-off table are in [README.md](README.md).

Credentials are handed over through the customer's secret store or in person, never by e-mail, ticket or in this repository.

## 1. Access by role

| Access | Needed by | What it gives | Granted by | Done |
|---|---|---|---|---|
| GitHub organisation, repository `VantaX-Org/Meridian` | Vendor engineering (L3); read access for L2 if agreed | Code, issues, pull requests, CI results, releases and release notes | Vendor delivery lead | |
| GitHub Container Registry (GHCR), `ghcr.io/vantax-org/meridian-*` | Customer infrastructure team (pull only) | Pulling the six release images. Test with `docker login ghcr.io` and `docker pull ghcr.io/vantax-org/meridian-api:<tag>`; see [docs/customer-deployment.md](../customer-deployment.md) | Vendor engineering (a read-only package token) | |
| Production host, SSH with sudo | Customer infrastructure team, L2 support | Compose commands, `scripts/update.sh`, the deploy script, backups, `docker/.env` (root-only) | Customer infrastructure team | |
| Meridian administrator account | Meridian administrator (customer), L2 support | Administration screens: users, licence, Aletheia engine, operations, audit | An existing Meridian administrator | |
| SAP RFC user | Basis team owns it; Meridian uses it | Reads SAP tables over RFC. The role is built from [docs/sap/authorisation-role-template.md](../sap/authorisation-role-template.md) | Basis team | |
| SuccessFactors API user | SuccessFactors administrator owns it; Meridian uses it | Reads SuccessFactors over OData. The connection takes a base URL, company id and an authentication type (basic by default). What the user can read depends on its role permissions; see [docs/successfactors-parity.md](../successfactors-parity.md) | Customer SuccessFactors administrator | |
| Monitoring and alert receiver | Customer infrastructure team, L2 support | Prometheus, Alertmanager and Grafana; see [monitoring-and-alerting.md](monitoring-and-alerting.md) | Customer infrastructure team | |
| Backup location off the host and the backup passphrase | Customer infrastructure team | Restoring `scripts/backup.sh` output, including `env.gpg` | Customer infrastructure team | |
| Licence portal or contact for Meridian and Aletheia licences | Customer service owner | Renewals; see [access-and-security-operations.md](access-and-security-operations.md#licences) | Vendor delivery lead | |

Not settled in the repository (to confirm, owner: vendor delivery lead):

- Who holds GitHub organisation owner rights after hand-over.
- Whether L2 support gets read access to the repository.
- How the GHCR pull token is issued, rotated and by whom.
- Who holds the `RELEASE_PUBLISH_TOKEN` repository secret used by `build-and-deploy.yml`.

## 2. Knowledge-transfer sessions

Hold the sessions listed in [knowledge-transfer-plan.md](knowledge-transfer-plan.md#proposed-training-sessions). This pack adds the following material to them.

| Session | Topic | Material | Held on | Attendees (roles) |
|---|---|---|---|---|
| A | What Meridian does, objects, roles, the 70 and 85 gates | [system-overview.md](system-overview.md) | | |
| B | Architecture, data flow and where data lives | [architecture.md](architecture.md) | | |
| C | User journeys and the screen map | [user-journeys-and-screens.md](user-journeys-and-screens.md) | | |
| D | Deploy, restart rules during an extraction, logs | [runbooks.md](runbooks.md#13-deploy-api-and-frontend-only-and-restart-rules-during-an-extraction), [troubleshooting.md](troubleshooting.md) | | |
| E | Development, tests, CI and releases (vendor engineering and any customer engineers) | [development-guide.md](development-guide.md), [design-and-i18n.md](design-and-i18n.md) | | |

## 3. Before sign-off

| Item | Done |
|---|---|
| Every access in section 1 granted and tested by the person who will use it | |
| Every session in section 2 and in the knowledge-transfer plan held | |
| Knowledge-transfer checklist complete (reverse shadow recorded) | |
| One deploy of api and frontend with the deploy script done under supervision | |
| One extraction followed in the worker log, from logon to `RFC sessions closed` | |
| Severity levels, targets and support hours agreed in [support-model.md](support-model.md) | |
| Open items in [known-issues.md](known-issues.md) and [docs/project/raid-log.md](../project/raid-log.md) walked through, each with an owner role | |
| Every "to confirm" item in this pack answered or accepted as open with an owner role | |

## 4. Sign-off

| Role | Confirms | Name | Date | Signature |
|---|---|---|---|---|
| Customer service owner | Access, sessions and checklist complete | | | |
| Customer infrastructure team lead | Host, registry, backup and monitoring access in place | | | |
| L2 support lead | Can deploy, read logs and run the runbooks | | | |
| Basis team lead | RFC user and role in place and owned | | | |
| SuccessFactors administrator | API user in place and owned | | | |
| Vendor engineering lead (L3) | Repository, CI and release knowledge handed over | | | |
| Vendor delivery lead | Handover complete | | | |

Names are filled in at sign-off only. The formal sign-off for the whole pack is in [README.md](README.md#sign-off).
