"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getNotifications, putRead, putReadAll } from "@/lib/api/v2/inbox";
import { useFixture } from "@/lib/api/v2/fixture";
import { approvalKeys } from "@/lib/v2/approvals-queries";
import { t } from "@/lib/v2/i18n";
import { listDataRequests } from "@/lib/api/v2/data-requests";
import { sendOwnerDigests } from "@/lib/api/v2/setup-d";
import { useUnreadMentions } from "@/lib/v2/roles-queries";
import { Badge, Button, Card, DataTable, EmptyState, StatTile } from "@/ui/kit";
import { Panel } from "./AdminPanels";
import { statusOf } from "@/lib/v2/status-vocab";
import { Row, Sec, errText, when } from "./ops/shared";
import { useToast } from "@/ui/kit";

/** The inbox: every notification, newest first, with mark read and a link to what it is about. */
export function Inbox() {
  const f = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const key = ["v2", "inbox", f];
  const q = useQuery({ queryKey: key, queryFn: () => getNotifications(100) });
  const rows = q.data?.items ?? [];
  const unread = rows.filter((r) => !r.is_read).length;
  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); await Promise.all([qc.invalidateQueries({ queryKey: key }), qc.invalidateQueries({ queryKey: approvalKeys.unread(f) })]); } catch (e) { toast(errText(e), "bad"); }
  };
  return (
    <Sec title={t("Inbox")} scope="inbox" q={[q]} stage lead={t("Everything that needs you, newest first.")}
      visual={<dl><StatTile label={t("Unread")} value={unread} /></dl>} context={t("{n} unread", { n: unread })}
      facts={[t("{n} notifications are unread.", { n: unread })]}
      actions={<Button variant="secondary" disabled={unread === 0} title={t("Mark every notification as read")} onClick={() => act(putReadAll)}>{t("Mark all read")}</Button>}>
      <Card title={t("Notifications")}>
        {rows.length === 0 ? <p className="mx-muted">{t("Your inbox is empty.")}</p> : (
          <DataTable label={t("Notifications")} rows={rows} rowKey={(r) => r.id} height={480}
            columns={[
              { key: "title", label: t("Notification"), render: (r) => (r.is_read ? r.title : <strong>{r.title}</strong>) },
              { key: "body", label: t("Detail"), render: (r) => r.body },
              { key: "at", label: t("Received"), render: (r) => when(r.created_at) },
              { key: "act", label: t("Actions"), render: (r) => (
                <Row>
                  {r.link ? <Button variant="ghost" href={r.link} title={t("Open what this is about")}>{t("Open")}</Button> : null}
                  {r.is_read ? null : <Button variant="ghost" title={t("Mark this one as read")} onClick={() => act(() => putRead(r.id))}>{t("Mark read")}</Button>}
                </Row>
              ) },
            ]} />
        )}
      </Card>
      <Mentions />
      <DataRequests />
      <Card title={t("My digest")} sub={t("Mail yourself the same summary owners get.")}
        action={<Button variant="secondary" title={t("Send me my digest by email now")} onClick={() => act(() => sendOwnerDigests())}>{t("Send my digest")}</Button>}>
        <p className="mx-muted">{t("The digest lists what is waiting on you across every object.")}</p>
      </Card>
    </Sec>
  );
}

/** Unread @mentions from comments. */
function Mentions() {
  const q = useUnreadMentions();
  return (
    <Panel title={t("Mentions")} sub={t("Comments that name you.")} q={q}>
      <dl><StatTile label={t("Unread mentions")} value={q.data?.count ?? 0} /></dl>
    </Panel>
  );
}

/** Data requests sent to me: values a steward asked me to fill in. */
function DataRequests() {
  const q = useQuery({ queryKey: ["v2", "inbox", useFixture(), "requests"], queryFn: () => listDataRequests(true) });
  const rows = q.data ?? [];
  return (
    <Panel title={t("Data requests")} sub={t("Values you were asked to supply.")} q={q}>
      {rows.length === 0 ? <EmptyState heading={t("No data requests for you")} /> : (
        <DataTable label={t("Data requests")} rows={rows} rowKey={(r) => r.id} height={220}
          columns={[
            { key: "m", label: t("Object"), render: (r) => r.module },
            { key: "n", label: t("Note"), render: (r) => r.note },
            { key: "p", label: t("Done"), render: (r) => `${r.total - r.open} / ${r.total}` },
            { key: "d", label: t("Due"), render: (r) => when(r.due_date) },
            { key: "s", label: t("Status"), render: (r) => <Badge tone={statusOf(r.status).tone}>{r.status}</Badge> },
            { key: "a", label: t("Actions"), render: () => <Button variant="ghost" href="/work/requests" title={t("Open this request")}>{t("Open")}</Button> },
          ]} />
      )}
    </Panel>
  );
}
