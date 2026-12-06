"""Generate docs/project/role-matrix.md from api/services/rbac.py, object_access.py and the admin sections.

    python scripts/gen_role_matrix.py          # rewrite the doc
    python scripts/gen_role_matrix.py --check  # exit 1 when the doc is stale (tests/test_role_matrix.py does this too)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api.routes.mdm_metrics import RESTRICTED_ROLES  # noqa: E402
from api.services import object_access, rbac  # noqa: E402

DOC = ROOT / "docs" / "project" / "role-matrix.md"
SECTIONS_TS = ROOT / "frontend" / "ui" / "screens" / "admin" / "sections.ts"

ROLES: tuple[str, ...] = (
    "platform_admin", "programme_lead", "data_steward", "data_owner", "analyst", "sap_basis", "auditor", "viewer",
    "process_analyst", "data_enhancer", "data_capturer",
    "admin", "manager", "steward", "approver", "ai_reviewer",
)

# Screens in the main navigation (frontend/app/(app)/Frame.tsx) and the action each needs; None = every role.
NAV: tuple[tuple[str, str, str | None], ...] = (
    ("Home", "/", None), ("Objects", "/o", None), ("Clean", "/work", None), ("Load", "/load", None),
    ("Monitor", "/monitor", None), ("Runs", "/runs", None), ("Insights", "/insights", None),
    ("Rules", "/rules", None), ("MDM", "/mdm", None), ("Systems", "/s", None), ("People", "/people", None),
    ("Requests", "/requests", None), ("Approvals", "/approvals", "approve"), ("Reports", "/reports", None),
    ("Admin", "/admin", None),
)

# Buttons gated in the screens (frontend/ui/screens/...) and the legacy action the API asks for behind each.
BUTTONS: tuple[tuple[str, str, str], ...] = (
    ("Approvals: approve, send back, send to SAP, resume, cancel, retry", "work/Approvals.tsx", "approve"),
    ("Approvals: hand over a batch", "work/Approvals.tsx", "assign"),
    ("Cleaning queue: approve or reject a proposal or group", "work/CleaningQueue.tsx", "approve"),
    ("Cleaning queue: apply or roll back", "work/CleaningQueue.tsx", "apply"),
    ("Load desk: approve or reject a load or write-back, accept high confidence", "load/LoadDesk.tsx", "approve"),
    ("Migration run: accept reconciliation, approve or reject a load", "load/MigrationRun.tsx", "approve"),
    ("Wave: sign off, delete", "load/Wave.tsx", "approve"),
    ("Wave: run wave analysis", "load/Wave.tsx", "analyse"),
    ("Runs: archive or restore a version", "runs/Runs.tsx", "analyse"),
    ("Rules: try, publish or delete a draft; apply or remove a pack; decide a fix draft; mine", "rules/RulesViews.tsx",
     "manage_rules"),
    ("Rules: approve a proposed AI rule", "rules/RulesViews.tsx", "review_ai_rules"),
    ("Reports: create a share link", "admin/ReportsD.tsx", "export"),
    ("Every export menu (kit ExportMenu)", "kit/ExportMenu.tsx", "export"),
    ("Admin licence: check licence now", "admin/access/Licence.tsx", "manage_system"),
    ("Operations schedules: add, edit, pause, remove", "admin/ops/Schedules.tsx", "manage_systems"),
    ("Triage settings: teams, rules, escalation chain", "admin/ops/Triage.tsx", "manage_triage"),
    ("Triage calendar, contact verification MX check", "admin/ops/TriageConfig.tsx", "manage_settings"),
    ("Systems: test connection, connect system", "systems/ConnectForm.tsx", "manage_systems"),
    ("Clean triage: apply to selected items", "work/Triage.tsx", "assign"),
    ("Home: pull every object", "home/Home.tsx", "trigger_sync"),
    ("Golden record: promote, save override, split out, write-back decision, undo merge, revert",
     "mdm/GoldenRecord.tsx", "approve"),
    ("Golden record: plan and simulate, send for approval", "mdm/GoldenRecord.tsx", "apply"),
    ("Survivorship: add or save rules", "mdm/Survivorship.tsx", "mdm.write"),
    ("Survivorship: approve, accept, override or reject a pick", "mdm/Survivorship.tsx", "approve"),
    ("Survivorship: approval switch", "mdm/Survivorship.tsx", "manage_settings"),
    ("Match: bulk merge, propose merges, merge, not a duplicate, clear constraint, apply weights",
     "mdm/Match.tsx", "approve"),
    ("Match board: bulk merge, merge this pair", "mdm/MatchBoard.tsx", "approve"),
    ("Match rules: add, switch, delete, run simulation", "mdm/MatchRules.tsx", "manage_rules"),
    ("Match rules: approve or reject a proposed rule", "mdm/MatchRules.tsx", "review_ai_rules"),
    ("Reference mapping: suggest with Aletheia", "mdm/catalogue/ReferenceScreen.tsx", "trigger_ai"),
    ("Reference mapping: propose", "mdm/catalogue/ReferenceScreen.tsx", "analyse"),
    ("Reference mapping: approve or reject", "mdm/catalogue/ReferenceScreen.tsx", "approve"),
    ("Rule mining: mine the latest run", "mdm/catalogue/MiningScreen.tsx", "mdm.write"),
    ("Rule mining: propose a rule, approve as a draft", "mdm/catalogue/MiningScreen.tsx", "manage_rules"),
    ("Glossary: fill from rule library; term save, mark reviewed", "mdm/catalogue/TermDetail.tsx", "approve"),
    ("Glossary term: draft with AI", "mdm/catalogue/TermDetail.tsx", "trigger_ai"),
    ("Processes: discover this process", "mdm/catalogue/ProcessesScreen.tsx", "run_process_discovery"),
    ("Request: approve or reject a step", "requests/RequestScreen.tsx", "approve"),
    ("Request: validate, submit, retry, cancel", "requests/RequestScreen.tsx", "mdm.write"),
    ("New request: save draft, validate, submit", "requests/RequestNewScreen.tsx", "mdm.write"),
    ("New request: defaults, critical fields, derivations", "requests/RequestNewScreen.tsx", "manage_workflows"),
    ("Workflows: new workflow, new version, activate", "requests/WorkflowsScreen.tsx", "manage_workflows"),
    ("Workflows: approve or reject a task", "requests/WorkflowsScreen.tsx", "approve"),
    ("Assignments: save to the template", "people/Assignments.tsx", "manage_settings"),
    ("Contracts: create, revise, new version, save terms", "people/Contracts.tsx", "manage_rules"),
    ("Contracts: activate", "people/Contracts.tsx", "approve"),
    ("Digests: new, edit, save, enable, send now", "people/Digests.tsx", "manage_settings|manage_digests"),
    ("People: make a share link", "people/People.tsx", "export"),
    ("People: invite a person or send an invitation", "people/People.tsx", "manage_users"),
    ("People: balance the work, plan or apply moves, remind", "people/sheets.tsx", "assign"),
    ("Steward board: allocate fixes", "people/StewardBoard.tsx", "apply"),
    ("Steward board: undo an auto batch", "people/StewardBoard.tsx", "approve"),
    ("Steward queue: approve, reject, escalate, bulk approve, save owner", "people/StewardQueue.tsx", "approve"),
)

FIXED_FINDINGS: tuple[str, ...] = (
    "Report schedules: PUT, DELETE and run under /reports/schedules need `export`, and run schedules under "
    "/schedules need `manage_systems`. tests/test_role_matrix.py pins both.",
    "\"Check with SAP\" needs `apply` or `approve` on the API. tests/test_role_matrix.py pins it.",
    "Export menus: the shared kit ExportMenu checks `export`, so every export menu is disabled for a role "
    "without it.",
    "Gated in the interface: admin licence check (`manage_system`), operations schedules (`manage_systems`), "
    "triage teams, rules and escalation (`manage_triage`, `manage_settings` or `manage_rules`), the triage "
    "calendar and contact verification (`manage_settings`), the system connection form (`manage_systems`), "
    "triage Apply in Clean (`assign`) and Pull every object on Home (`trigger_sync`). Exceptions billing was "
    "already gated, and View as already shows only for `manage_users`.",
    "The MDM screen shows viewer and process_analyst a no-access message instead of an empty state.",
    "Inner MDM, people and requests screens (golden record, match, survivorship, match rules, catalogue, "
    "workflows, request decisions, contracts, digests, steward queue and board) disable each write button "
    "for a role without the action its API route asks for, and say why.",
)

OPEN_FINDINGS: tuple[str, ...] = ()


def _mark(ok: bool) -> str:
    return "yes" if ok else "-"


def admin_sections() -> list[tuple[str, list[str]]]:
    src = SECTIONS_TS.read_text(encoding="utf-8")
    return [(m.group(1), re.findall(r'"([a-z_.]+)"', m.group(2)))
            for m in re.finditer(r'label: \(\) => t\("([^"]+)"\).*?needs: \[([^\]]*)\]', src)]


def render() -> str:
    perms = {r: set(rbac.permissions_for(r)) for r in ROLES}
    out: list[str] = [
        "# NXT Meridian role matrix",
        "",
        "Generated by `scripts/gen_role_matrix.py` from `api/services/rbac.py`, `api/services/object_access.py` and "
        "`frontend/ui/screens/admin/sections.ts`. Do not edit by hand: run the script, and `tests/test_role_matrix.py` "
        "fails when this file is stale. `frontend/e2e/role-matrix.spec.ts` checks the screens per role in the browser.",
        "",
        f"There are {len(ROLES)} built-in roles, {len(rbac.RESOURCES)} resources and {len(rbac.ACTIONS)} actions, "
        f"so the grid below holds {len(ROLES) * len(rbac.RESOURCES) * len(rbac.ACTIONS)} cells. Each role holds a set "
        "of legacy actions (the strings routes check with `require_permission`); the resource grid is what those "
        "actions imply through `LEGACY_ACTION_MAP`. The persona roles come first; the five legacy keys at the end "
        "keep working for older tenants.",
        "",
        "## Roles",
        "",
        "| Role | Name | Legacy actions held |",
        "|---|---|---|",
    ]
    for r in ROLES:
        out.append(f"| `{r}` | {rbac.BUILTIN_NAMES.get(r, r)} | {len(perms[r])} |")

    out += ["", "## Resource grid", "",
            "One table per role. `yes` means the role may take that action on that resource; `-` means the API "
            "refuses it (HTTP 403).", ""]
    for r in ROLES:
        grid = rbac.resource_matrix(perms[r])
        out += [f"### {rbac.BUILTIN_NAMES.get(r, r)} (`{r}`)", "",
                "| Resource | " + " | ".join(rbac.ACTIONS) + " |",
                "|---|" + "---|" * len(rbac.ACTIONS)]
        for res in rbac.RESOURCES:
            out.append(f"| {res} | " + " | ".join(_mark(grid[res][a]) for a in rbac.ACTIONS) + " |")
        out.append("")

    keys = sorted(set().union(*perms.values()))
    out += ["## Legacy actions per role", "",
            "The strings the API checks. Columns follow the role order above.", "",
            "| Action | " + " | ".join(f"`{r}`" for r in ROLES) + " |",
            "|---|" + "---|" * len(ROLES)]
    for k in keys:
        out.append(f"| `{k}` | " + " | ".join(_mark(k in perms[r]) for r in ROLES) + " |")

    out += ["", "## Screens", "",
            "Every role sees every primary screen except Approvals, which only roles holding `approve` see in the "
            "menu. A role that opens a screen it may not use (by link or bookmark) sees \"You do not have access to "
            "...\" with a prompt to ask a tenant administrator.", "",
            "| Screen | Path | Needs | " + " | ".join(f"`{r}`" for r in ROLES) + " |",
            "|---|---|---|" + "---|" * len(ROLES)]
    for label, path, need in NAV:
        out.append(f"| {label} | `{path}` | {f'`{need}`' if need else 'sign-in'} | "
                   + " | ".join(_mark(need is None or need in perms[r]) for r in ROLES) + " |")

    out += ["", "### Admin sections", "",
            "An admin section opens when the role holds any one of the listed actions; the others show the no-access "
            "state.", "",
            "| Section | Needs any of | " + " | ".join(f"`{r}`" for r in ROLES) + " |",
            "|---|---|" + "---|" * len(ROLES)]
    for label, needs in admin_sections():
        out.append(f"| {label} | {', '.join(f'`{n}`' for n in needs)} | "
                   + " | ".join(_mark(any(n in perms[r] for n in needs)) for r in ROLES) + " |")

    out += ["", "### Buttons", "",
            "Buttons stay visible and are disabled when the role lacks the action the API asks for, so the reason is "
            "clear and the layout does not shift.", "",
            "| Button | Screen | Needs | " + " | ".join(f"`{r}`" for r in ROLES) + " |",
            "|---|---|---|" + "---|" * len(ROLES)]
    for label, screen, need in BUTTONS:
        alts = need.split("|")
        out.append(f"| {label} | `{screen}` | {' or '.join(f'`{n}`' for n in alts)} | "
                   + " | ".join(_mark(any(n in perms[r] for n in alts)) for r in ROLES) + " |")

    admins = ", ".join(f"`{r}`" for r in object_access._ADMIN_ROLES)
    readers = ", ".join(f"`{r}`" for r in object_access._READER_ROLES)
    out += ["", "## Assigned and unassigned objects", "",
            "Role permissions say what a person may do; object assignment says where. An object (a module such as "
            "material master or Employee Central) is assigned through a steward assignment (as steward or deputy) or "
            "a module-scoped role grant.", "",
            "| Who | Assigned object | Unassigned object | HR objects (SuccessFactors, hcm) |",
            "|---|---|---|---|",
            f"| {admins} | everything | everything | everything |",
            f"| {readers} | view and change, as the role allows | view only; any change is refused with "
            "`object_not_assigned` | only when assigned |",
            "| every other role | view and change, as the role allows | not shown; direct requests are refused with "
            "`object_not_assigned` | only when assigned |",
            "",
            f"Read actions ({', '.join(f'`{a}`' for a in sorted(rbac.READ_ACTIONS))}) never need an assignment "
            "beyond seeing the object. A reader role with no assignment at all may not make any change.",
            "",
            f"MDM views are empty for {', '.join(f'`{r}`' for r in sorted(RESTRICTED_ROLES))}.",
            "", "## Fixed findings", ""]
    out += [f"{i}. {f}" for i, f in enumerate(FIXED_FINDINGS, 1)]
    out += ["", "## Open findings", ""]
    out += [f"{i}. {f}" for i, f in enumerate(OPEN_FINDINGS, 1)] or ["None."]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        sys.exit(0 if DOC.exists() and DOC.read_text(encoding="utf-8") == text else 1)
    DOC.write_text(text, encoding="utf-8")
    print(f"wrote {DOC.relative_to(ROOT)}")
