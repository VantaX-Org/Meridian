import { t } from "@/lib/v2/i18n";
import type { ComparePair } from "@/lib/api/v2/compare";
import type { FieldMapping, MigrationRun, TargetTemplate } from "@/lib/api/v2/migration";
import type { MigrationWave } from "@/lib/api/v2/reports";
import type { Lane, LaneCard } from "@/ui/kit";
import { humanize, pct, when } from "./common";

type Href = (p: string) => string;
const band = (s: number | null | undefined): "target" | "warning" | "critical" | undefined => (s == null ? undefined : s >= 85 ? "target" : s >= 70 ? "warning" : "critical");
const verdictOf = (v: string | null | undefined) =>
  v === "go" || v === "passing" ? "go" : v === "conditional" || v === "at_risk" ? "risk" : v === "no-go" || v === "no_go" ? "nogo" : "none";
const mod = (m: string) => ({ code: m, description: humanize(m) });

/** Waves by their last verdict: no-go first, then at risk, go, and waves never assessed. */
export function wavesLanes(waves: MigrationWave[], href: Href): Lane[] {
  const card = (w: MigrationWave): LaneCard => ({
    id: w.id,
    title: w.name,
    href: href(`/load/waves/${w.id}`),
    code: w.modules[0] ? mod(w.modules[0]) : undefined,
    value: w.last_score == null ? undefined : { text: pct(w.last_score), band: band(w.last_score) },
    facts: [
      `${t("Target date")}: ${w.target_date ? when(w.target_date) : t("Not set")}`,
      ...(w.modules.length > 1 ? [`${t("Objects")}: ${w.modules.length}`] : []),
      ...(w.signed_off_at ? [`${t("Signed off")}: ${when(w.signed_off_at)}`] : []),
    ],
  });
  const of = (k: string) => waves.filter((w) => verdictOf(w.last_verdict) === k).map(card);
  return [
    { id: "nogo", label: t("No-go"), tone: "stop", cards: of("nogo") },
    { id: "risk", label: t("At risk"), tone: "watch", cards: of("risk") },
    { id: "go", label: t("Go"), tone: "go", cards: of("go") },
    { id: "none", label: t("Not assessed"), tone: "neutral", cards: of("none") },
  ];
}

/** Runs by readiness: no-go first, then conditional, go, and runs still without a verdict. */
export function runsLanes(runs: MigrationRun[], href: Href, title: (r: MigrationRun) => string): Lane[] {
  const card = (r: MigrationRun): LaneCard => ({
    id: r.id,
    title: title(r),
    href: href(`/load/runs/${r.id}`),
    code: r.modules[0] ? mod(r.modules[0]) : undefined,
    value: r.readiness_score == null ? undefined : { text: pct(r.readiness_score), band: band(r.readiness_score) },
    facts: [
      ...(r.records_blocked ? [`${t("Records blocked")}: ${r.records_blocked}`] : []),
      ...(r.modules.length > 1 ? [`${t("Objects")}: ${r.modules.length}`] : []),
      when(r.created_at),
    ],
  });
  const of = (k: string) => runs.filter((r) => verdictOf(r.readiness_verdict) === k).map(card);
  return [
    { id: "nogo", label: t("No-go"), tone: "stop", cards: of("nogo") },
    { id: "risk", label: t("At risk"), tone: "watch", cards: of("risk") },
    { id: "go", label: t("Go"), tone: "go", cards: of("go") },
    { id: "none", label: t("Not assessed"), tone: "neutral", cards: of("none") },
  ];
}

/** Kept templates by column coverage: columns still to map, every column matched, not read yet. Picking a card selects it. */
export function templateLanes(rows: TargetTemplate[], pick: (r: TargetTemplate) => void, selected?: string): Lane[] {
  const card = (r: TargetTemplate): LaneCard => ({
    id: r.id,
    title: r.name,
    value: r.coverage ? { text: `${r.coverage.matched} / ${r.coverage.columns}`, band: r.coverage.matched < r.coverage.columns ? "warning" : "target" } : undefined,
    facts: [r.filename, `${t("Version")}: ${r.version}`, ...(r.last_fill_at ? [`${t("Last filled")}: ${when(r.last_fill_at)}`] : [])],
    onSelect: () => pick(r),
    selected: r.id === selected,
  });
  return [
    { id: "open", label: t("Columns to map"), tone: "watch", cards: rows.filter((r) => r.coverage && r.coverage.matched < r.coverage.columns).map(card) },
    { id: "full", label: t("Every column matched"), tone: "go", cards: rows.filter((r) => r.coverage && r.coverage.matched >= r.coverage.columns).map(card) },
    { id: "none", label: t("Not read yet"), tone: "neutral", cards: rows.filter((r) => !r.coverage).map(card) },
  ];
}

/** The field map by decision: waiting for confirmation, not migrated, confirmed. Source field shows its text. */
export function fieldMapLanes(maps: FieldMapping[]): Lane[] {
  const card = (m: FieldMapping): LaneCard => ({
    id: m.id,
    title: m.dest_table && m.dest_field ? `${m.dest_table}.${m.dest_field}` : t("Not migrated"),
    code: { code: m.source_field, description: m.source_def?.description ?? undefined },
    facts: [...(m.target_def?.description ? [m.target_def.description] : []), ...(m.transform_note ? [m.transform_note] : [])],
  });
  const open = maps.filter((m) => !m.is_confirmed);
  return [
    { id: "open", label: t("Waiting for confirmation"), tone: "watch", cards: open.filter((m) => m.dest_field).map(card) },
    { id: "skip", label: t("Not migrated"), tone: "neutral", cards: open.filter((m) => !m.dest_field).map(card) },
    { id: "done", label: t("Confirmed"), tone: "go", cards: maps.filter((m) => m.is_confirmed).map(card) },
  ];
}

/** Pairs by how the actual target DQS compares with the projection: below it, on it, never compared. */
export function pairLanes(pairs: ComparePair[], href: Href): Lane[] {
  const gap = (p: ComparePair) => {
    const s = p.last?.scores;
    return s && s.projected != null && s.actual != null ? s.projected - s.actual : null;
  };
  const card = (p: ComparePair): LaneCard => ({
    id: p.id,
    title: `${p.source.name} / ${p.target.name}`,
    href: href(`/load/compare/${p.id}`),
    code: mod(p.module),
    value: p.last?.scores?.actual == null ? undefined : { text: pct(p.last.scores.actual), band: band(p.last.scores.actual) },
    facts: [
      `${t("Source DQS")}: ${pct(p.last?.scores?.source)}`,
      `${t("Projected target DQS")}: ${pct(p.last?.scores?.projected)}`,
      p.last?.at ? `${t("Last compared")}: ${when(p.last.at)}` : t("Never"),
    ],
  });
  const below = pairs.filter((p) => (gap(p) ?? 0) > 0).sort((a, b) => (gap(b) ?? 0) - (gap(a) ?? 0));
  return [
    { id: "below", label: t("Below the projection"), tone: "watch", cards: below.map(card) },
    { id: "on", label: t("On the projection"), tone: "go", cards: pairs.filter((p) => gap(p) !== null && (gap(p) ?? 0) <= 0).map(card) },
    { id: "none", label: t("Not compared yet"), tone: "neutral", cards: pairs.filter((p) => gap(p) === null).map(card) },
  ];
}
