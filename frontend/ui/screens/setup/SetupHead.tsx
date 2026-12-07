"use client";

import type { ReactNode } from "react";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { PageHeader, SetupTabs, type SetupTab } from "@/ui/kit";

/** Setup screen head: sub-tabs, then the one PageHeader with its trail, a sentence headline made from live data, a lead line and the screen's actions. */
export function SetupHead({ at, crumb, headline, lead, actions }: { at: SetupTab; crumb: string; headline: string; lead?: ReactNode; actions?: ReactNode }) {
  const fx = useFixture();
  return (
    <>
      <SetupTabs at={at} />
      <PageHeader crumbs={[{ label: t("Home"), href: withFixture("/", fx) }, { label: t("Setup") }, { label: crumb }]} title={headline} lead={lead} actions={actions} />
    </>
  );
}
