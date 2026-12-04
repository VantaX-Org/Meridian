import { t } from "@/lib/v2/i18n";
import { describeField } from "@/lib/v2/sap-fields";
import type { BackAfterClean } from "@/lib/api/remediation";
import type { FieldShift } from "@/lib/api/v2/anomaly-rules";
import type { FirewallModuleRow } from "@/lib/api/v2/dq-firewall";
import type { LearnedBreak } from "@/lib/api/v2/learned-monitors";
import type { DriftAlert, ObjectContract } from "@/lib/api/v2/step9";
import type { Lane, LaneCard } from "@/ui/kit";
import { day, modText, n0, n1, pc, sevLabel } from "./shared";

/** Lanes for the Monitor views. Each builder is pure; the screens keep their tables below the lanes. */

type Band = NonNullable<LaneCard["value"]>["band"];
const sevBand = (s: string): Band => (s === "critical" || s === "high" ? "critical" : s === "medium" ? "warning" : "target");
const lane = <T,>(rows: T[], card: (r: T) => LaneCard) => (id: string, label: string, tone: Lane["tone"], keep: (r: T) => boolean): Lane =>
  ({ id, label, tone, cards: rows.filter(keep).map(card) });

type BackRule = BackAfterClean["rules"][number];
/** Rules after a clean: still coming back lately, came back earlier, or held since the clean. */
export function backLanes(rules: BackRule[]): Lane[] {
  const make = lane([...rules].sort((a, b) => b.back - a.back), (r) => ({
    id: r.check_id,
    title: r.message ?? r.check_id,
    code: { code: r.check_id, description: r.message ?? t("Rule") },
    value: { text: n0(r.back), unit: t("Came back"), band: r.back_recent > 0 ? "critical" : r.back > 0 ? "warning" : "target" },
    facts: [`${t("Fixed")}: ${n0(r.fixed)}`, `${t("Recently")}: ${n0(r.back_recent)}`],
  }));
  return [
    make("recent", t("Coming back now"), "stop", (r) => r.back_recent > 0),
    make("before", t("Came back before"), "watch", (r) => r.back_recent === 0 && r.back > 0),
    make("held", t("Held since the clean"), "go", (r) => r.back === 0),
  ];
}

/** Learned breaks by what was decided: open, in hand (acknowledged or snoozed), expected. Picking a card opens its evidence. */
export function learnedLanes(breaks: LearnedBreak[], onPick: (b: LearnedBreak) => void, picked: string | null): Lane[] {
  const make = lane(breaks, (b) => ({
    id: b.id,
    title: modText(b.module),
    code: { code: b.subject_code || b.metric, description: b.subject_description ?? b.metric },
    value: { text: n1(b.observed), unit: t("Seen"), band: b.status === "open" ? sevBand(b.severity) : "target" },
    badge: { tone: b.severity === "critical" || b.severity === "high" ? "stop" : "watch", label: sevLabel(b.severity) },
    facts: [`${t("Expected")}: ${t("{a} to {b}", { a: n1(b.expected_low), b: n1(b.expected_high) })}`, `${t("Detected")}: ${day(b.detected_at)}`],
    onSelect: () => onPick(b),
    selected: picked === b.id,
  }));
  return [
    make("open", t("Open"), "stop", (b) => b.status === "open"),
    make("hand", t("In hand"), "watch", (b) => b.status === "acknowledged" || b.status === "snoozed"),
    make("expected", t("Expected"), "neutral", (b) => b.status === "expected" || b.status === "below_minimum"),
  ];
}

/** Field shifts by severity. The card number is the blank share now. */
export function shiftLanes(rows: FieldShift[]): Lane[] {
  const make = lane(rows, (r) => ({
    id: r.id,
    title: modText(r.module),
    code: { code: r.field, description: r.field_description ?? describeField(r.field) ?? r.field },
    value: { text: pc(r.current?.blank_pct), unit: t("Blank now"), band: sevBand(r.severity) },
    badge: { tone: "info", label: r.kind === "null_spike" ? t("Blank spike") : t("Unexpected code") },
    facts: [`${t("Blank before")}: ${pc(r.previous?.blank_pct)}`, `${t("Detected")}: ${day(r.detected_at)}`],
  }));
  return [
    make("high", t("Critical or high"), "stop", (r) => r.severity === "critical" || r.severity === "high"),
    make("medium", t("Medium"), "watch", (r) => r.severity === "medium"),
    make("low", t("Low"), "info", (r) => r.severity === "low"),
  ];
}

/** Configuration drift: changes that touch rules first, then changes no rule reads. */
export function driftLanes(alerts: DriftAlert[]): Lane[] {
  const make = lane(alerts, (a) => ({
    id: a.id,
    title: a.system_name ?? a.system_id ?? t("System"),
    code: a.areas[0] ? { code: a.areas[0].area, description: t("{area}: {added} added, {removed} removed, {changed} changed", { area: a.areas[0].area, added: a.areas[0].added, removed: a.areas[0].removed, changed: a.areas[0].changed }) } : undefined,
    value: { text: n0(a.rules.length), unit: t("Rules affected"), band: a.rules.length > 0 ? "warning" : "target" },
    badge: a.rescore_queued ? { tone: "info", label: t("Queued") } : undefined,
    facts: [`${t("Detected")}: ${day(a.created_at)}`, `${t("Areas changed")}: ${n0(a.areas.length)}`],
  }));
  return [
    make("rules", t("Rules affected"), "watch", (a) => a.rules.length > 0),
    make("none", t("No rule affected"), "neutral", (a) => a.rules.length === 0),
  ];
}

/** Data contracts: enforced breaches stop a run, so they lead; then breaches only reported; then contracts met. */
export function contractLanes(cs: ObjectContract[]): Lane[] {
  const make = lane(cs, (c) => ({
    id: c.contract_id,
    title: c.name,
    code: { code: c.producer, description: modText(c.producer) },
    value: { text: n0(c.breaches.length), unit: t("Breaches"), band: c.breaches.length === 0 ? "target" : c.enforce ? "critical" : "warning" },
    badge: { tone: c.enforce ? "stop" : "neutral", label: c.enforce ? t("Enforced") : t("Not enforced") },
    facts: [`${t("Consumer")}: ${c.consumer}`, ...c.breaches.map((b) => `${b.metric} ${n1(b.actual)} / ${n1(b.threshold)}`)],
  }));
  return [
    make("enforced", t("Enforced breach"), "stop", (c) => c.enforce && c.breaches.length > 0),
    make("reported", t("Reported breach"), "watch", (c) => !c.enforce && c.breaches.length > 0),
    make("met", t("Met"), "go", (c) => c.breaches.length === 0),
  ];
}

/** The gate per object: objects with blocked records first. */
export function gateLanes(rows: FirewallModuleRow[]): Lane[] {
  const make = lane([...rows].sort((a, b) => b.blocked - a.blocked), (r) => ({
    id: r.module,
    title: modText(r.module),
    code: { code: r.module, description: modText(r.module) },
    value: { text: n0(r.blocked), unit: t("Blocked"), band: r.blocked > 0 ? "critical" : "target" },
    facts: [`${t("Checked")}: ${n0(r.checked)}`, `${t("Passed")}: ${n0(r.passed)}`],
  }));
  return [
    make("blocking", t("Blocking"), "stop", (r) => r.blocked > 0),
    make("clear", t("All passed"), "go", (r) => r.blocked === 0),
  ];
}
