"use client";

import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { formatInt } from "@/lib/format";
import { useFixture } from "@/lib/api/v2/fixture";
import { listDefinitions, listRequests } from "@/lib/api/v2/requests";
import { getStewardMetrics } from "@/lib/api/v2/stewardship";
import { getAllDelegations, listContracts } from "@/lib/api/v2/roles";
import { listPolicyPacks, type PolicyPack } from "@/lib/api/v2/step10";
import { verifyAudit } from "@/lib/api/v2/admin";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Card, PageHeader, StatTile, useAletheiaScope } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { useHref } from "@/ui/screens/mdm/shared";
import { GovernStrip } from "@/ui/screens/govern/Strip";

type Link = { path: string; title: () => string; body: () => string };

/** Every governance and workflow screen, grouped so a steward or owner finds each one from one place. */
const GROUPS: { title: () => string; links: Link[] }[] = [
  {
    title: () => t("Workflow"),
    links: [
      { path: "/approvals", title: () => t("Approvals"), body: () => t("Workflow tasks and change requests waiting for your decision.") },
      { path: "/requests", title: () => t("Change requests"), body: () => t("Create, submit, track and decide changes to master data.") },
      { path: "/requests/workflows", title: () => t("Workflow definitions"), body: () => t("Approval steps, conditions and versions for each object.") },
      { path: "/requests/analytics", title: () => t("Request analytics"), body: () => t("Throughput, cycle time and rejections of change requests.") },
      { path: "/work/queues", title: () => t("Steward queues"), body: () => t("Held fixes per steward, Manual or Auto mode, and how long items have waited.") },
      { path: "/work/requests", title: () => t("Data requests"), body: () => t("Requests to owners for values the data cannot supply.") },
    ],
  },
  {
    title: () => t("Policy and rules"),
    links: [
      { path: "/rules?view=packs", title: () => t("Policy packs"), body: () => t("Regulatory rule packs, their submit gates and evidence.") },
      { path: "/rules/promotion", title: () => t("Rule promotion"), body: () => t("Rules moving from draft to live, with who approved each step.") },
      { path: "/people/contracts", title: () => t("Data contracts"), body: () => t("Agreements between producers and consumers on quality, with compliance.") },
      { path: "/load/waves", title: () => t("Wave gates"), body: () => t("The quality gates a migration wave must pass before it loads.") },
    ],
  },
  {
    title: () => t("Ownership and stewardship"),
    links: [
      { path: "/people/stewardship", title: () => t("Stewardship"), body: () => t("Backlog, overdue items and SLA compliance per steward.") },
      { path: "/people/assignments", title: () => t("Ownership"), body: () => t("Who owns and stewards each object.") },
      { path: "/people", title: () => t("Delegations"), body: () => t("Out-of-office cover: who decides for whom, and until when.") },
      { path: "/admin/triage", title: () => t("Escalation chain"), body: () => t("Who an item goes to when it is not handled in time.") },
    ],
  },
  {
    title: () => t("Audit and privacy"),
    links: [
      { path: "/admin/audit", title: () => t("Audit trail"), body: () => t("Every change and decision, in a tamper-evident chain.") },
      { path: "/admin/subject-requests", title: () => t("Subject requests"), body: () => t("Data subject access and erasure requests.") },
    ],
  },
];

const OPEN = new Set(["submitted", "in_approval"]);

/** A rate that may come as a fraction or as a percentage. */
const pct = (v: number) => `${Math.round(v * (v <= 1 ? 100 : 1))}%`;

/** One live count. Each reads on its own, so a role that may not read one source still sees the others. */
function useCount<T>(key: string, fn: () => Promise<T>) {
  const fx = useFixture();
  return useQuery({ queryKey: ["v2", "governance", key, fx], queryFn: fn, staleTime: 30_000, retry: false });
}

function Tile({ label, note, q, value }: { label: string; note: string; q: { isLoading: boolean; isError: boolean }; value: () => ReactNode }) {
  const shown = q.isLoading ? t("Loading") : q.isError ? t("Not available") : value();
  return <StatTile label={label} value={shown} note={note} />;
}

/** The four policy packs as giant percentages: the share of each pack's evidencing rules that a run has measured. */
function PackPercents({ packs }: { packs: { isLoading: boolean; isError: boolean; data?: { packs: PolicyPack[] } } }) {
  if (packs.isError) return <p className="mx-muted" role="status">{t("Policy packs could not be read")}</p>;
  if (packs.isLoading) return <p className="mx-muted" role="status">{t("Loading")}</p>;
  const list = (packs.data?.packs ?? []).slice(0, 4);
  if (list.length === 0) return <p className="mx-muted" role="status">{t("No policy pack is available")}</p>;
  return (
    <dl className="mx-tiles" aria-label={t("Policy packs, share of evidencing rules measured")}>
      {list.map((p) => {
        const c = p.coverage;
        const share = c.rules_evidencing ? Math.round((c.rules_measured / c.rules_evidencing) * 100) : null;
        return <StatTile key={p.id} label={`${p.id} ${p.name}`} value={share === null ? t("n/a") : `${share}%`}
          note={`${p.applied ? t("Applied") : t("Not applied")}. ${t("{n} rules measured", { n: formatInt(c.rules_measured) })}`} />;
      })}
    </dl>
  );
}

/** Governance and workflow in one place: live counts from each governance source, then every screen that works on them. */
export function Governance() {
  useInterfaceLang();
  const crumbs = useCrumbs();
  const href = useHref();
  const requests = useCount("requests", () => listRequests({ view: "all" }));
  const mine = useCount("to-approve", () => listRequests({ view: "to_approve" }));
  const defs = useCount("definitions", listDefinitions);
  const steward = useCount("steward", getStewardMetrics);
  const contracts = useCount("contracts", listContracts);
  const packs = useCount("packs", listPolicyPacks);
  const delegations = useCount("delegations", getAllDelegations);
  const audit = useCount("audit", verifyAudit);

  const open = requests.data?.items.filter((r) => OPEN.has(r.status)).length ?? null;
  const waiting = mine.data?.items.length ?? null;
  const backlog = steward.data?.backlog_total ?? null;
  const overdue = steward.data?.overdue_count ?? null;

  useAletheiaScope({
    key: "governance",
    label: t("Asking about governance"),
    suggestions: [t("What is waiting for a decision?"), t("Is the audit trail intact?")],
    answer: () => ({
      text: open !== null && backlog !== null
        ? t("{open} change requests are open and {backlog} steward items are waiting, {overdue} of them overdue.", { open, backlog, overdue: overdue ?? 0 })
        : t("Some governance sources could not be read for your role, so only part of the picture is shown."),
      evidence: [t("Change requests, steward metrics and the audit chain, read now")],
      actions: [{ id: "approvals", label: t("Open approvals"), href: href("/approvals") }],
    }),
  });

  const activeDefs = defs.data?.items.filter((d) => d.active).length ?? 0;
  const activeContracts = contracts.data?.contracts.filter((c) => c.status === "active").length ?? 0;
  const activeDelegations = delegations.data?.delegations.filter((d) => d.state === "active").length ?? 0;

  return (
    <>
      <PageHeader variant="stage" crumbs={crumbs("governance")} title={t("Governance")} context={t("Workflow, approvals, policy, ownership and audit")}
        visual={<PackPercents packs={packs} />}
        actions={<Button variant="primary" href={href("/requests")} title={t("Open the change requests that are submitted or in approval")}>{open === null ? t("Review open changes") : t("Review {n} open changes", { n: formatInt(open) })}</Button>} />
      <GovernStrip line={open !== null && backlog !== null ? t("{open} change requests are open and {backlog} steward items are waiting, {overdue} of them overdue.", { open, backlog, overdue: overdue ?? 0 }) : null}
        empty={t("Aletheia reads governance once the sources answer.")}
        actions={[{ id: "approvals", label: t("Open approvals"), href: href("/approvals"), title: t("Workflow tasks waiting for your decision") }, { id: "audit", label: t("Audit trail"), href: href("/admin/audit"), title: t("Every change and decision in a tamper-evident chain") }]} />
      <div className="mx-col">
        <dl className="mx-tiles">
          <Tile q={mine} label={t("Waiting for you")} note={t("Change requests you may decide")} value={() => formatInt(waiting ?? 0)} />
          <Tile q={requests} label={t("Open change requests")} note={t("Submitted or in approval")} value={() => formatInt(open ?? 0)} />
          <Tile q={defs} label={t("Active workflows")} note={t("Workflow definitions in force")} value={() => formatInt(activeDefs)} />
          <Tile q={steward} label={t("Steward backlog")} note={t("{n} overdue", { n: formatInt(overdue ?? 0) })} value={() => formatInt(backlog ?? 0)} />
          <Tile q={steward} label={t("SLA compliance")} note={t("Steward items closed within their SLA")} value={() => pct(steward.data?.sla_compliance_rate ?? 0)} />
          <Tile q={contracts} label={t("Active contracts")} note={t("{n} contracts in all", { n: formatInt(contracts.data?.total ?? 0) })} value={() => formatInt(activeContracts)} />
          <Tile q={packs} label={t("Policy packs applied")} note={t("{n} packs available", { n: formatInt(packs.data?.packs.length ?? 0) })} value={() => formatInt(packs.data?.applied ?? 0)} />
          <Tile q={delegations} label={t("Active delegations")} note={t("Out-of-office cover in force")} value={() => formatInt(activeDelegations)} />
          <Tile q={audit} label={t("Audit chain")} note={t("{n} entries checked", { n: formatInt(audit.data?.rows_checked ?? 0) })} value={() => (audit.data?.ok ? t("Intact") : t("Broken"))} />
        </dl>
        {GROUPS.map((g) => (
          <Card key={g.title()} title={g.title()}>
            <div className="mx-tiles">
              {g.links.map((l) => <Button key={l.path} variant="secondary" href={href(l.path)} title={l.body()}>{l.title()}</Button>)}
            </div>
            <ul className="mx-muted">
              {g.links.map((l) => <li key={l.path}><strong>{l.title()}</strong> {l.body()}</li>)}
            </ul>
          </Card>
        ))}
      </div>
    </>
  );
}
