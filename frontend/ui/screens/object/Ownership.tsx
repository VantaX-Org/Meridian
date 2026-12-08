"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getObjectOwners, putOwner } from "@/lib/api/v2/mdm";
import { listDefinitions } from "@/lib/api/v2/requests";
import { useAssignable } from "@/lib/v2/approvals-queries";
import { failureText } from "@/lib/v2/errors";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, Select, Skeleton } from "@/ui/kit";

type Assignee = { rule?: string; of?: string; users?: string[]; roles?: string[]; action?: string };
type Slot = "owner" | "steward" | "approver";
type Row = { key: Slot; role: string; name: string | null; byRule?: string; note: string };

/** Who approves a fix batch on this object: the first step of the active fix-batch workflow, resolved the way the server resolves it. */
function approverOf(a: Assignee | undefined, owner: string | null, steward: string | null, names: Map<string, string>): Omit<Row, "key" | "role"> {
  const how = t("First step of the active fix-batch workflow.");
  if (!a) return { name: null, note: t("No approval step is set. An admin can add one in Workflows.") };
  if (a.rule === "data_owner" && a.of === "field") return { name: null, byRule: t("Field stewards"), note: t("The steward of each changed field approves. {how}", { how }) };
  if (a.rule === "data_owner") return owner || steward ? { name: owner ?? steward, note: how } : { name: null, note: t("Approval goes to the object owner, and none is set. Someone with the assign permission can set one.") };
  if (a.rule === "users") return { name: (a.users ?? []).map((id) => names.get(id) ?? id).join(", ") || null, note: how };
  if (a.rule === "manager") return { name: null, byRule: t("Requester's manager"), note: t("The requester's manager approves. {how}", { how }) };
  const perm = a.action ?? (a.roles?.join(", ") || "approve");
  return { name: null, byRule: t("Anyone holding {perm}", { perm }), note: t("Four-eyes: never the person who asked. {how}", { how }) };
}

/** Owner, steward and approver of this object in one block, from /owners and the active fix-batch workflow. */
export function Ownership({ module }: { module: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const session = useV2Session();
  const allowed = session.can("assign") && !session.shared && !session.viewAs;
  const ownersKey = ["owners", "object", fx];
  const owners = useQuery({ queryKey: ownersKey, queryFn: getObjectOwners, staleTime: 5 * 60_000, retry: false });
  const defs = useQuery({ queryKey: ["workflows", "definitions", fx], queryFn: listDefinitions, staleTime: 5 * 60_000, retry: false });
  const people = useAssignable(true);
  const [pick, setPick] = useState<Record<string, string>>({});
  const row = (owners.data ?? []).find((o) => o.ref === module);
  const save = useMutation({
    mutationFn: (slot: "owner" | "steward") => putOwner("object", module, slot === "owner" ? pick.owner : row?.owner_user_id ?? null, slot === "steward" ? pick.steward : row?.steward_user_id ?? null),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ownersKey }),
  });
  if (owners.isLoading || defs.isLoading) return <Card title={t("Ownership")}><Skeleton lines={3} label={t("Loading the ownership")} /></Card>;
  const owner = row?.owner_name ?? null;
  const steward = row?.steward_name ?? null;
  const active = (defs.data?.items ?? []).find((d) => d.object_kind === "fix_batch" && d.active);
  const steps = (active?.definition as { steps?: { assignee?: Assignee }[] } | undefined)?.steps;
  // No active fix-batch definition: the server falls back to its default, one four-eyes step for anyone holding approve.
  const assignee = active ? steps?.[0]?.assignee : { rule: "role", action: "approve" };
  const names = new Map((people.data ?? []).map((p) => [p.id, p.name]));
  const unset = allowed ? t("Not set. Pick a person to assign one.") : t("Not set. Someone with the assign permission can assign one.");
  const rows: Row[] = [
    { key: "owner", role: t("Owner"), name: owner, note: owner ? t("Accountable for this object's data.") : unset },
    { key: "steward", role: t("Steward"), name: steward, note: steward ? t("Looks after the records day to day.") : unset },
    { key: "approver", role: t("Approver"), ...approverOf(assignee, owner, steward, names) },
  ];
  const person = (r: Row) => {
    if (r.name) return r.name;
    if (r.byRule) return <Badge tone="info">{r.byRule}</Badge>;
    if (r.key === "approver" || !allowed) return <Badge tone="watch">{t("Not set")}</Badge>;
    const slot = r.key;
    return (
      <span className="mx-links">
        <Select
          value={pick[slot] ?? ""}
          onChange={(e) => setPick({ ...pick, [slot]: e.target.value })}
          aria-label={t("Choose the {role}", { role: r.role })}
          options={[{ value: "", label: t("Choose") }, ...(people.data ?? []).map((p) => ({ value: p.id, label: p.name }))]}
        />
        <Button variant="secondary" title={save.isPending ? t("Working on it, wait for it to finish.") : !pick[slot] ? t("Pick a person first.") : t("Assign this person to the role.")} disabled={!pick[slot] || save.isPending} onClick={() => save.mutate(slot)}>{t("Assign")}</Button>
      </span>
    );
  };
  return (
    <Card title={t("Ownership")} sub={t("Who owns, looks after and approves changes to this object.")}>
      <DataTable
        label={t("Ownership")}
        rowKey={(r) => r.key}
        rows={rows}
        columns={[
          { key: "role", label: t("Role"), render: (r) => r.role },
          { key: "name", label: t("Person"), render: person },
          { key: "note", label: t("Basis"), render: (r) => <span className="mx-muted">{r.note}</span> },
        ]}
      />
      {save.isError ? <p role="alert" className="mx-muted">{failureText(save.error)}</p> : null}
    </Card>
  );
}
