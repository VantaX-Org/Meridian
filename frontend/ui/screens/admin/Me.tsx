"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getMyDeliveries, sendTestNotification } from "@/lib/api/v2/admin";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { putSubscriptions } from "@/lib/api/v2/roles";
import { rolesKeys, useSubscriptions } from "@/lib/v2/roles-queries";
import { Button, Card, DataTable, Badge, EmptyState, Toggle, useSheet } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { PrefsForm } from "./PrefsForm";
import { ApiKeysPanel } from "./AdminPanels";
import { TwoStepCard } from "./access/Security";
import { DelegationPanel, FollowingPanel, ShareLinksPanel, ShortcutsCard } from "./MePanels";
import { Row, Sec, useAct, when } from "./ops/shared";

// Delivery codes from api/services/user_notifications.py, shown as words.
const KIND: Record<string, () => string> = { critical: () => t("Critical finding"), digest: () => t("Digest"), test: () => t("Test") };
const CHANNEL: Record<string, () => string> = { email: () => t("Email"), in_app: () => t("In app") };
const STATUS: Record<string, () => string> = { pending: () => t("Waiting"), sent: () => t("Sent"), failed: () => t("Failed"), no_backend: () => t("No mail server set up"), skipped: () => t("Skipped") };
const word = (m: Record<string, () => string>, k: string) => m[k]?.() ?? k;

/** Me: my settings, my delivery log, and links to my inbox, licence, help and version. */
export function Me() {
  const f = useFixture();
  const sheet = useSheet();
  const d = useQuery({ queryKey: ["v2", "admin", f, "me", "deliveries"], queryFn: () => getMyDeliveries(20) });
  const { run, busy } = useAct("me");
  const rows = d.data?.items ?? [];
  return (
    <Sec title={t("Me")} scope="me" q={[d]} stage lead={t("Your settings, what you follow and how you are told.")} context={t("Your settings and notifications")}
      facts={[t("{n} notifications were sent to you lately.", { n: rows.length })]}
      actions={<Button variant="secondary" href="/me/inbox" title={t("Open your inbox")}>{t("Inbox")}</Button>}>
      <Card title={t("Preferences")}><PrefsForm /></Card>
      <TwoStepCard />
      <Card title={t("Certificates")} action={<Button variant="secondary" href="/learn" title={t("Open your learning and certificates")}>{t("Open learning")}</Button>}><p className="mx-muted">{t("Your courses, certificates and the learning path for your role.")}</p></Card>
      <Subscriptions />
      <FollowingPanel />
      <DelegationPanel />
      <ShareLinksPanel />
      <ApiKeysPanel />
      <ShortcutsCard />
      <Card title={t("Notification log")} action={<Button variant="ghost" disabled={busy} title={t("Send yourself a test notification")} onClick={() => run(() => sendTestNotification(), t("Test notification sent."))}>{t("Send a test")}</Button>}>
        {rows.length === 0 ? <EmptyState heading={t("Nothing has been sent to you yet.")} /> : (
          <DataTable label={t("Notification log")} rows={rows} rowKey={(r) => r.id} height={280}
            columns={[
              { key: "kind", label: t("Kind"), render: (r) => `${word(KIND, r.kind)} (${word(CHANNEL, r.channel)})` },
              { key: "status", label: t("Status"), render: (r) => <Badge tone={statusOf(r.status).tone}>{word(STATUS, r.status)}</Badge> },
              { key: "err", label: t("Detail"), render: (r) => r.error ?? "" },
              { key: "at", label: t("Sent"), render: (r) => when(r.created_at) },
            ]} />
        )}
      </Card>
      <Card title={t("More")}>
        <Row>
          <Button variant="secondary" title={t("Show your licence")} onClick={() => sheet.open("licence")}>{t("Licence")}</Button>
          <Button variant="secondary" title={t("Show the installed version")} onClick={() => sheet.open("update")}>{t("Version")}</Button>
          <Button variant="secondary" title={t("Open help")} onClick={() => sheet.open("help")}>{t("Help")}</Button>
          <Button variant="secondary" title={t("Open notification settings")} onClick={() => sheet.open("notify")}>{t("Notification settings")}</Button>
        </Row>
      </Card>
    </Sec>
  );
}

/** Which events reach me. Each switch saves at once through PUT /me/subscriptions. */
function Subscriptions() {
  const f = useFixture();
  const qc = useQueryClient();
  const q = useSubscriptions();
  const { run, busy } = useAct("me");
  const events = q.data?.events ?? [];
  const save = (event: string, on: boolean) => run(async () => {
    const r = await putSubscriptions({ [event]: on });
    qc.setQueryData(rolesKeys.subs(f), r);
    return r;
  }, on ? t("You will be told about this.") : t("You will not be told about this."));
  return (
    <Card title={t("What you are told about")}>
      {events.length === 0 ? <EmptyState heading={t("No events to choose from.")} /> : events.map((e) => (
        <Row key={e.event}>
          <Toggle label={e.label} checked={e.enabled} disabled={busy} title={busy ? t("Wait for the last action to finish.") : undefined} onChange={(v) => save(e.event, v)} />
        </Row>
      ))}
    </Card>
  );
}
