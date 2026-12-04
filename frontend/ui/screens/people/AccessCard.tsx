"use client";

import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { useAccessRequests, useLicence } from "@/lib/v2/admin-queries";
import { whole } from "@/lib/v2/format";
import { moduleText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import { useCan } from "@/ui/screens/admin/common";
import { Button, Card, Code, EmptyState, ErrorState, Skeleton, StatTile } from "@/ui/kit";
import { day } from "./common";

/**
 * Who may sign in and what the licence allows, on the People page. Shown to people who manage users only.
 * Roles export and import has no API, so the card says so instead of showing a button that does nothing.
 */
export function AccessCard() {
  const fx = useFixture();
  const can = useCan();
  const allowed = can("manage_users");
  const lic = useLicence();
  const reqs = useAccessRequests(allowed);
  if (!allowed) return null;
  const l = lic.data;
  const open = reqs.data?.filter((r) => r.status === "open").length ?? 0;
  return (
    <Card title={t("Access and licence")} sub={t("Who may sign in, what is waiting for a decision and what the licence allows.")}>
      {lic.isError ? <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void lic.refetch()} />
        : !l ? <Skeleton lines={3} label={t("Loading {screen}", { screen: t("Licence") })} />
        : (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Licence valid to")} value={day(l.expiry_date)} note={t("{n} days left", { n: whole(l.days_remaining ?? 0) })} />
              <StatTile label={t("Seats used")} value={`${whole(l.seats_used ?? 0)} / ${whole(l.seats ?? 0)}`} note={t("Named users")} bar={l.seats ? Math.min(100, ((l.seats_used ?? 0) / l.seats) * 100) : 0} barTone="data" />
              <StatTile label={t("Access requests")} value={whole(open)} note={t("Waiting for a decision")} />
            </dl>
            {l.enabled_modules.length === 0 ? <EmptyState heading={t("No modules are licensed")} body={t("Ask your account contact to add modules to the licence.")} /> : (
              <ul className="mx-links" aria-label={t("Licensed modules")}>
                {l.enabled_modules.map((m) => <li key={m}><Code code={m} description={moduleText(m)} /></li>)}
              </ul>
            )}
          </>
        )}
      <div className="mx-links">
        <Button variant="secondary" href={withFixture("/admin/users", fx)}>{t("Manage users and grants")}</Button>
        <Button variant="secondary" href={withFixture("/admin/roles", fx)}>{t("Role matrix")}</Button>
        <Button variant="secondary" href={withFixture("/admin/licence", fx)}>{t("Licence")}</Button>
      </div>
      <p className="mx-muted">{t("Roles cannot be exported or imported yet. The API has no endpoint for it.")}</p>
    </Card>
  );
}
