"use client";

import Link from "next/link";
import "./insights.css";
import { formatPct } from "@/lib/format";
import { fixed, v2Locale, whole } from "@/lib/v2/format";

import { useQuery } from "@tanstack/react-query";
import { useRef, type ReactNode } from "react";
import { exportGrid } from "@/lib/api/v2/roles";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { EmptyState, ErrorState, ExportMenu, FieldChip, Skeleton, type Severity } from "@/ui/kit";
import { formatDate } from "@/lib/format";

/** One read, keyed with the fixture flag so ?fixture=1 never shares a cache with live data. */
export function useQ<T>(key: string, fn: () => Promise<T>, extra: unknown[] = [], enabled = true) {
  const fixture = useFixture();
  return useQuery({ queryKey: ["b8", key, fixture, ...extra], queryFn: fn, enabled });
}

export const n0 = (n: number | null | undefined): string => (n === null || n === undefined ? t("n/a") : whole(Math.round(n)));
export const n1 = (n: number | null | undefined): string => (n === null || n === undefined ? t("n/a") : fixed(Math.round(n * 10) / 10, 1));
export const pc = (n: number | null | undefined): string => (n === null || n === undefined ? t("n/a") : formatPct(n));
export const money = (n: number | null | undefined, cur?: string | null): string => {
  if (n === null || n === undefined) return t("n/a");
  const v = new Intl.NumberFormat(v2Locale(), { notation: "compact", maximumFractionDigits: 1 }).format(n);
  return cur ? `${cur} ${v}` : v;
};
export const day = (iso: string | null | undefined): string => (iso ? formatDate(iso, "date") : t("n/a"));

const SEV = new Set(["critical", "high", "medium", "low", "info", "good"]);
export const sevOf = (s: string | null | undefined): Severity => (s && SEV.has(s) ? (s as Severity) : "info");
export const sevLabel = (s: string | null | undefined): string => {
  const v = sevOf(s);
  return v === "critical" ? t("Critical") : v === "high" ? t("High") : v === "medium" ? t("Medium") : v === "low" ? t("Low") : v === "good" ? t("Good") : t("Info");
};

/** Human text for a module code: material_master reads "Material master". The code stays beside it. */
export const modText = (m: string): string => moduleText(m);
export const Mod = ({ code }: { code: string }) => <FieldChip code={code} description={modText(code)} />;

/** Loading, error and empty in one place so every tab handles all three. */
export function Gate({ q, empty, emptyHeading, emptyBody, children }: {
  q: { isLoading: boolean; isError: boolean; refetch: () => unknown };
  empty: boolean;
  emptyHeading: string;
  emptyBody?: string;
  children: ReactNode;
}) {
  if (q.isLoading) return <Skeleton lines={5} label={t("Loading")} />;
  if (q.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (empty) return <EmptyState heading={emptyHeading} body={emptyBody} />;
  return <>{children}</>;
}

export interface Col<T> { key: string; label: string; render: (r: T) => ReactNode; end?: boolean }

/**
 * A plain small table. Kit DataTable is for long lists; these are short and need no scroll box.
 * With two or more rows it offers "Export view": the workbook holds the cell text exactly as shown, so a code keeps the
 * description beside it. `id` is a stable id (never translated text) that names the export file. `active` marks one row (a chart point the reader picked).
 */
export function Tbl<T>({ id, cols, rows, rowKey, label, active }: { id: string; cols: Col<T>[]; rows: T[]; rowKey: (r: T) => string; label: string; active?: string | null }) {
  const ref = useRef<HTMLTableElement>(null);
  const exportView = () => {
    const keys = cols.map((c) => c.key);
    const body = [...(ref.current?.tBodies[0]?.rows ?? [])].map((tr) => Object.fromEntries(keys.map((k, i) => [k, (tr.cells[i]?.textContent ?? "").trim()])));
    return exportGrid({
      title: label.slice(0, 80), route: `insights-${id.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "view"}`.slice(0, 64),
      columns: cols.map((c) => ({ key: c.key, header: c.label.slice(0, 120) })), rows: body, total: rows.length,
    });
  };
  return (
    <div className="mx-table">
      <table ref={ref} className="b8-tbl" aria-label={label}>
        <thead><tr>{cols.map((c) => <th key={c.key} scope="col" data-end={c.end ? "" : undefined}>{c.label}</th>)}</tr></thead>
        <tbody>{rows.map((r) => {
          const k = rowKey(r);
          return <tr key={k} data-active={active === k ? "true" : undefined} aria-current={active === k ? "true" : undefined}>{cols.map((c) => <td key={c.key} data-end={c.end ? "" : undefined}>{c.render(r)}</td>)}</tr>;
        })}</tbody>
      </table>
      {rows.length > 1 ? <div className="b8-tbl-foot"><ExportMenu label={t("Export view")} formats={[{ id: "xlsx", label: "XLSX" }]} count={rows.length} onExport={exportView} /></div> : null}
    </div>
  );
}

/** Links between the sibling insight screens, so every one is one click from the others. */
export function InsightsNav({ here }: { here: "insights" | "money" | "score" | "forecast" | "value" | "monitor" | "controls" }) {
  const items: { id: typeof here; href: string; label: string }[] = [
    { id: "insights", href: "/insights", label: t("Insights") },
    { id: "money", href: "/insights/money", label: t("Cost and owners") },
    { id: "score", href: "/insights/score", label: t("Score lens") },
    { id: "forecast", href: "/insights/forecast", label: t("Forecast") },
    { id: "value", href: "/insights/value", label: t("Value") },
    { id: "monitor", href: "/monitor", label: t("Monitor") },
    { id: "controls", href: "/monitor/controls", label: t("Controls") },
  ];
  return (
    <nav className="mx-tabs" aria-label={t("Insight screens")}>
      {items.map((i) => <Link key={i.id} href={i.href} className="mx-tab" aria-current={i.id === here ? "page" : undefined}>{i.label}</Link>)}
    </nav>
  );
}
