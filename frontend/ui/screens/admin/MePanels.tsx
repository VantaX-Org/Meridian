"use client";

import { useQueryClient } from "@tanstack/react-query";
import { deleteWatch, revokeDelegation, revokeShareLink } from "@/lib/api/v2/roles";
import { useMyDelegations, useMyWatches, useShareLinks } from "@/lib/v2/roles-queries";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, EmptyState, ShortcutSheet, useToast } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { Panel } from "./AdminPanels";
import { day, errText } from "./ops/shared";

/** Run a write, toast the result, then refresh the roles reads. */
function useWrite() {
  const qc = useQueryClient();
  const toast = useToast();
  return async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast(done, "good"); await qc.invalidateQueries({ queryKey: ["v2", "roles"] }); await qc.invalidateQueries({ queryKey: ["v2"] }); } catch (e) { toast(errText(e), "bad"); }
  };
}

/** What I follow, from GET /watches/mine, with a stop button each. */
export function FollowingPanel() {
  const q = useMyWatches();
  const write = useWrite();
  const rows = q.data?.watches ?? [];
  return (
    <Panel title={t("Following")} sub={t("{n} things you follow", { n: rows.length })} q={q}>
      {rows.length === 0 ? <EmptyState heading={t("You follow nothing yet")} body={t("Follow an object or a finding to be told when it changes.")} /> : (
        <DataTable label={t("Following")} rows={rows} rowKey={(r) => `${r.target_kind}:${r.target_id}`} height={220}
          columns={[
            { key: "k", label: t("Kind"), render: (r) => r.target_kind },
            { key: "i", label: t("Item"), render: (r) => <code>{r.target_id}</code> },
            { key: "e", label: t("Events"), render: (r) => (r.events.length ? r.events.join(", ") : t("All")) },
            { key: "a", label: t("Actions"), render: (r) => <Button variant="ghost" title={t("Stop following this")} onClick={() => write(() => deleteWatch(r.target_kind, r.target_id), t("You no longer follow this."))}>{t("Stop")}</Button> },
          ]} />
      )}
    </Panel>
  );
}

/** Who covers for me while I am away, and who I cover for. Setting one up is in People. */
export function DelegationPanel() {
  const q = useMyDelegations();
  const write = useWrite();
  const away = q.data?.away ?? [];
  const covering = q.data?.covering ?? [];
  const rows = [...away.map((d) => ({ d, mine: true })), ...covering.map((d) => ({ d, mine: false }))];
  return (
    <Panel title={t("Delegation")} sub={t("Who covers you, and who you cover.")} q={q}
      action={<Button variant="secondary" href="/people" title={t("Set up cover in People")}>{t("Set up cover")}</Button>}>
      {rows.length === 0 ? <EmptyState heading={t("No cover arranged")} /> : (
        <DataTable label={t("Delegation")} rows={rows} rowKey={(r) => r.d.id} height={200}
          columns={[
            { key: "w", label: t("Who"), render: (r) => (r.mine ? t("{name} covers you", { name: r.d.to_name }) : t("You cover {name}", { name: r.d.from_name })) },
            { key: "f", label: t("From"), render: (r) => day(r.d.starts_on) },
            { key: "u", label: t("Until"), render: (r) => day(r.d.ends_on) },
            { key: "s", label: t("State"), render: (r) => <Badge tone={statusOf(r.d.state).tone}>{r.d.state}</Badge> },
            { key: "a", label: t("Actions"), render: (r) => (r.mine && (r.d.state === "active" || r.d.state === "scheduled")
              ? <Button variant="ghost" title={t("End this cover now")} onClick={() => write(() => revokeDelegation(r.d.id), t("Cover ended."))}>{t("End")}</Button> : null) },
          ]} />
      )}
    </Panel>
  );
}

/** Share links I made, with open counts and a revoke button each. */
export function ShareLinksPanel() {
  const q = useShareLinks(false);
  const write = useWrite();
  const rows = q.data?.links ?? [];
  return (
    <Panel title={t("Share links")} sub={t("{n} links", { n: rows.length })} q={q}>
      {rows.length === 0 ? <EmptyState heading={t("You have shared no links")} body={t("Use Share on any screen to make a read-only link.")} /> : (
        <DataTable label={t("Share links")} rows={rows} rowKey={(r) => r.id} height={220}
          columns={[
            { key: "l", label: t("Link"), render: (r) => r.label ?? r.route },
            { key: "o", label: t("Opened"), render: (r) => String(r.open_count) },
            { key: "x", label: t("Expires"), render: (r) => day(r.expires_at) },
            { key: "s", label: t("State"), render: (r) => <Badge tone={statusOf(r.state_word).tone}>{r.state_word}</Badge> },
            { key: "a", label: t("Actions"), render: (r) => (r.state_word === "active"
              ? <Button variant="ghost" title={t("Stop this link working")} onClick={() => write(() => revokeShareLink(r.id), t("Link revoked."))}>{t("Revoke")}</Button> : null) },
          ]} />
      )}
    </Panel>
  );
}

/** The keys that work everywhere. */
export function ShortcutsCard() {
  const items = [
    { keys: "?", label: t("Show these shortcuts") },
    { keys: "Ctrl K", label: t("Search and jump anywhere") },
  ];
  return (
    <Card title={t("Shortcuts")} sub={t("Press ? on any screen.")}>
      <ShortcutSheet items={items} triggerLabel={t("Show shortcuts")} />
    </Card>
  );
}
