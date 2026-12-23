"use client";

import { getRulePrecisionOf, type Demotion } from "@/lib/api/v2/rule-precision";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Card, DataTable, EmptyState, ErrorState, IntervalBar, Skeleton } from "@/ui/kit";
import { useQ } from "../people/common";
import { intervalWords } from "./Precision";
import { pct } from "./format";

const notFound = (e: unknown) => (e as { response?: { status?: number }; status?: number } | null)?.response?.status === 404 || (e as { status?: number } | null)?.status === 404;
const day = (iso: string) => formatDate(iso, "date");

/** What happened to a rule, in words. */
export function demotionLine(d: Demotion): string {
  const n = (d.n_eff ?? 0);
  const rejected = d.precision == null ? 0 : Math.round((1 - d.precision) * n);
  if (d.state === "advisory") return t("Made advisory on {date}: {reject} of {n} judged not an issue", { date: day(d.created_at), reject: rejected, n });
  if (d.state === "restored") return t("Restored on {date}: {why}", { date: d.ended_at ? day(d.ended_at) : day(d.created_at), why: d.restore_reason === "rule_changed" ? t("the rule changed") : d.note ?? t("a person restored it") });
  if (d.state === "dismissed") return t("Dismissed on {date}", { date: d.ended_at ? day(d.ended_at) : day(d.created_at) });
  if (d.state === "shadow") return t("Would have been made advisory on {date}. Shadow: nothing was changed.", { date: day(d.created_at) });
  return t("Proposed on {date}, needs approval", { date: day(d.created_at) });
}

/** The banner at the top of an advisory rule. */
export function AdvisoryBanner({ checkId }: { checkId: string }) {
  const q = useQ(["rule-precision-of", checkId], () => getRulePrecisionOf(checkId));
  const since = q.data?.demotions.find((d) => d.state === "advisory");
  if (!since) return null;
  return <p role="status" className="mx-muted">{t("Advisory since {date}. It still runs. It does not count in the score.", { date: day(since.created_at) })}</p>;
}

/** The Why tab card: measured precision, the counts, revisions and the demotion history. */
export function RulePrecisionCard({ checkId }: { checkId: string }) {
  const q = useQ(["rule-precision-of", checkId], () => getRulePrecisionOf(checkId));
  const heading = t("Measured precision");
  if (q.isPending) return <Card title={heading}><Skeleton lines={3} label={t("Loading rule precision")} /></Card>;
  if (q.isError && notFound(q.error)) return <Card title={heading}><p className="mx-muted">{t("Not judged yet")}</p></Card>;
  if (q.isError || !q.data) return <Card title={heading}><ErrorState heading={t("Rule precision could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></Card>;
  const { rule, revisions, demotions } = q.data;
  if (!rule.rated && rule.real + rule.reject === 0) return <Card title={heading}><EmptyState heading={t("Not judged yet")} body={t("Precision appears when stewards sign records off as not an issue, fix them or accept the risk.")} /></Card>;
  return (
    <Card title={heading} sub={t("{reject} of {n} not an issue, by {people} people", { reject: rule.reject, n: rule.real + rule.reject, people: rule.actors })}>
      <div className="mx-col">
        <IntervalBar low={rule.wilson_low} high={rule.wilson_high} point={rule.precision} floor={demotions.find((d) => d.floor != null)?.floor ?? null} label={intervalWords(rule)} />
        <p>{intervalWords(rule)}</p>
        <DataTable label={t("Precision per revision")} rows={revisions} rowKey={(r) => String(r.revision)} height={160}
          columns={[
            { key: "r", label: t("Revision"), align: "end", render: (r) => <code className="mx-code">{r.revision}</code> },
            { key: "s", label: t("First seen"), render: (r) => day(r.first_seen_at) },
            { key: "j", label: t("Judged"), render: (r) => t("{reject} of {n} not an issue", { reject: r.reject, n: r.real + r.reject }) },
            { key: "p", label: t("Precision"), align: "end", render: (r) => pct(r.precision) },
          ]} />
        {demotions.length ? <ul className="mx-col">{demotions.map((d) => <li key={d.id}>{demotionLine(d)}</li>)}</ul> : <p className="mx-muted">{t("No demotion has happened to this rule.")}</p>}
      </div>
    </Card>
  );
}
