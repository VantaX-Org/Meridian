"use client";

import type { ReactNode } from "react";
import { formatPct } from "@/lib/format";
import { withFixture, useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { Badge, ErrorState, Skeleton } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { formatDate } from "@/lib/format";

/** "fi_gl" reads "FI general ledger": machine ids go through the shared labels; text that is already a label stays as it is. */
export const humanize = (m: string): string => (/^[a-z0-9]+([_-][a-z0-9]+)*$/.test(m) ? labelText(m) : m);
export const pct = (n: number | null | undefined): string => (n === null || n === undefined ? t("n/a") : formatPct(n));
export const when = (iso: string | null | undefined): string => (iso ? formatDate(iso, "date") : "");
export const useHref = () => { const fx = useFixture(); return (p: string) => withFixture(p, fx); };
/** The back link every Load sub-page passes to the page header; `to` is the parent screen. */
export const useBack = (to = "/load", label = t("Back to Load")) => { const h = useHref(); return { href: h(to), label }; };

export const verdictLabel = (v: string | null | undefined): string =>
  v === "go" || v === "passing" ? t("Go") : v === "conditional" || v === "at_risk" ? t("At risk") : v === "no-go" || v === "no_go" ? t("No-go") : v === "not_run" ? t("Not run") : t("Not assessed");

/** The verdict as a status badge: tone from the one status vocabulary, icon and word together. */
export function Verdict({ v }: { v: string | null | undefined }) {
  return <Badge tone={statusOf(v ?? "not_run").tone}>{verdictLabel(v)}</Badge>;
}

/** Loading, error or the body. `page`: the Gate stands in for the whole page (it wraps the PageHeader), so its error
 * heading is the page's one h1; inside a card or a tab it is a plain line under the page's own title. */
export function Gate({ loading, error, retry, children, what, page = false }: { loading: boolean; error: boolean; retry?: () => void; children: ReactNode; what: string; page?: boolean }) {
  if (loading) return <Skeleton lines={8} label={t("Loading {what}", { what })} />;
  const h = t("{what} could not be loaded", { what });
  if (error) return <ErrorState heading={h.charAt(0).toLocaleUpperCase() + h.slice(1)} retryLabel={t("Try again")} onRetry={retry} page={page} />;
  return <>{children}</>;
}

export function AskButton() {
  return;
}
