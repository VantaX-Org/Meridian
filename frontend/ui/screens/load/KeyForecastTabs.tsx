"use client";

/** The tab bodies of a key forecast: summary, collisions, number ranges, mapping and segments. Each one reads for itself and has its own loading, empty and error state. */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  decideMappingRules, decideOverrides, getCollisions, getForecastRun, getMappingRules, getOverrides, getSegments,
  type Collision, type CollisionClass, type KeyObjectId, type MappingRule, type Override, type RangeRow, type Scenario, type SegmentRow, type Validation,
} from "@/lib/api/v2/key-forecast";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, Chip, DataTable, EmptyState, ErrorState, FieldChip, Skeleton, StatTile, useSheet, useToast } from "@/ui/kit";
import { useQ } from "../people/common";
import { classWords, objectName, overrideLine, rangeWords, ruleWords, violationWords, whyWords } from "./keyText";

const partError = (retry: () => void) => <ErrorState heading={t("This part of the forecast could not be loaded")} retryLabel={t("Try again")} onRetry={retry} />;

export function useRun(runId: string | undefined) {
  return useQ(["key-run", runId ?? ""], () => getForecastRun(runId ?? ""), Boolean(runId));
}

function NotRun({ onRun, can }: { onRun?: () => void; can: boolean }) {
  return <EmptyState heading={t("Not forecast yet")} body={t("Run the forecast to see which numbers would collide.")} action={onRun ? <Button variant="primary" disabled={!can} title={can ? undefined : roleReason("analyse")} onClick={onRun}>{t("Run forecast")}</Button> : undefined} />;
}

/** Keys and counts per object, with what the forecast could not read. */
export function SummaryTab({ runId, onRun }: { runId?: string; onRun: () => void }) {
  const can = useCan();
  const q = useRun(runId);
  if (!runId) return <NotRun onRun={onRun} can={can("analyse")} />;
  if (q.isPending) return <Skeleton lines={5} label={t("Loading the forecast")} />;
  if (q.isError || !q.data) return partError(() => void q.refetch());
  const run = q.data;
  const rows = Object.entries(run.summary ?? {});
  if (!rows.length) return <NotRun onRun={onRun} can={can("analyse")} />;
  const cov = run.coverage;
  return (
    <div className="mx-col">
      {rows.map(([obj, s]) => (
        <Card key={obj} title={objectName(obj)}>
          <dl className="mx-tiles">
            <StatTile label={t("Keys compared")} value={whole(s.keys)} />
            <StatTile label={t("Free")} value={whole(s.free)} note={t("No clash in the target")} />
            <StatTile label={t("Same object")} value={whole(s.same_object)} note={t("Held in both systems")} />
            <StatTile label={t("Different object under one number")} value={whole(s.different_object)} note={s.needs_decision ? t("{n} need a decision", { n: whole(s.needs_decision) }) : undefined} />
            <StatTile label={t("Same object under another number")} value={whole(s.duplicate_of)} />
            <StatTile label={t("Outside the target ranges")} value={whole(s.range_state?.outside_all ?? 0)} />
            <StatTile label={t("Reached by the target counter later")} value={whole(s.range_state?.in_internal_ahead ?? 0)} />
          </dl>
          {obj === "material" && s.base_unit_differs ? <p role="status">{t("Base unit differs on {n} materials held in both", { n: whole(s.base_unit_differs) })}</p> : null}
        </Card>
      ))}
      {cov?.tables_missing?.length ? <p className="mx-muted">{t("Not read: {tables}", { tables: [...new Set(cov.tables_missing.map((m) => m.table))].join(", ") })}</p> : null}
      {cov?.fuzzy_not_scored ? <p className="mx-muted">{t("{n, plural, one {# clashing number was not scored for a likely match (over the limit)} other {# clashing numbers were not scored for a likely match (over the limit)}}", { n: whole(cov.fuzzy_not_scored) })}</p> : null}
      {cov?.fuzzy_unavailable ? <p className="mx-muted">{t("{n, plural, one {# clashing number could not be scored: no match rules are active for its object} other {# clashing numbers could not be scored: no match rules are active for their object}}", { n: whole(cov.fuzzy_unavailable) })}</p> : null}
      {cov?.ranges_unresolved?.length ? <p className="mx-muted">{t("Number ranges not resolved for {groups}", { groups: [...new Set(cov.ranges_unresolved.map((m) => `${m.object}:${m.group_value || "*"}`))].join(", ") })}</p> : null}
    </div>
  );
}

const CLASSES: CollisionClass[] = ["same_object", "different_object", "duplicate_of", "free"];

/** Every source key with the verdict on it; the ones that need a person have a Decide action. */
export function CollisionsTab({ scenario, runId, onRun }: { scenario: Scenario; runId?: string; onRun: () => void }) {
  const can = useCan();
  const sheet = useSheet();
  const [object, setObject] = useState<KeyObjectId>(scenario.objects[0] ?? "material");
  const [cls, setCls] = useState<CollisionClass | null>(null);
  const [needs, setNeeds] = useState(false);
  const q = useQ(["key-collisions", runId ?? "", object, cls ?? "", needs], () => getCollisions(runId ?? "", { object, class: cls ?? undefined, needs_decision: needs || undefined, limit: 200 }), Boolean(runId));
  if (!runId) return <NotRun onRun={onRun} can={can("analyse")} />;
  return (
    <div className="mx-col">
      <div className="mx-chips">
        {scenario.objects.map((o) => <Chip key={o} selected={object === o} onClick={() => setObject(o)}>{objectName(o)}</Chip>)}
        {CLASSES.map((c) => <Chip key={c} selected={cls === c} onClick={() => setCls(cls === c ? null : c)}>{classWords(c)}</Chip>)}
        <Chip selected={needs} onClick={() => setNeeds(!needs)}>{t("Needs a decision")}</Chip>
      </div>
      {q.isPending ? <Skeleton lines={5} label={t("Loading the collisions")} />
        : q.isError || !q.data ? partError(() => void q.refetch())
        : q.data.items.length === 0 ? <EmptyState heading={t("No collision of this kind")} />
        : (
          <DataTable<Collision> label={t("Collisions")} rows={q.data.items} rowKey={(c) => `${c.source_system_id}:${c.source_key}`} height={380}
            columns={[
              { key: "k", label: t("Source key"), sort: (c) => c.source_key, render: (c) => <code className="mx-code">{c.source_key}</code> },
              { key: "g", label: t("Group"), sort: (c) => c.group_value, render: (c) => (c.group_value ? <FieldChip code={c.group_value} description="" /> : "") },
              { key: "c", label: t("Class"), sort: (c) => c.class, render: (c) => classWords(c.class) },
              { key: "t", label: t("Target key"), render: (c) => (c.target_key ? <code className="mx-code">{c.target_key}</code> : "") },
              { key: "w", label: t("Why"), render: (c) => whyWords(c) },
              { key: "r", label: t("Range"), render: (c) => <span>{rangeWords(c.range_state)}{c.range_state === "in_internal_ahead" && c.reached_in_months != null ? <span className="mx-muted">{t(", in {n} months", { n: c.reached_in_months })}</span> : null}</span> },
              { key: "p", label: t("New number"), render: (c) => (c.override ? <span>{overrideLine(c.override)}</span> : c.proposed_target_key ? <code className="mx-code">{c.proposed_target_key}</code> : "") },
              { key: "d", label: "", render: (c) => (c.needs_decision || c.class === "different_object" || c.class === "duplicate_of" ? <Button variant={c.needs_decision && !c.override ? "secondary" : "ghost"} disabled={!can("analyse")} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => sheet.open("key-override", { scenarioId: scenario.id, object, collision: c })}>{t("Decide")}</Button> : null) },
            ]} />
        )}
    </div>
  );
}

const monthsBadge = (m: number | null, rate: number | null) =>
  m == null ? <span className="mx-muted">{rate == null ? t("No date to forecast from") : t("n/a")}</span> : <Badge tone={m < 12 ? "stop" : m < 24 ? "watch" : "go"}>{t("{n, plural, one {# month} other {# months}}", { n: m })}</Badge>;

/** The target's intervals, how full each is, and how long it lasts before and after the merge. */
export function RangesTab({ runId, onRun, configHref }: { runId?: string; onRun: () => void; configHref: string }) {
  const can = useCan();
  const q = useRun(runId);
  if (!runId) return <NotRun onRun={onRun} can={can("analyse")} />;
  if (q.isPending) return <Skeleton lines={5} label={t("Loading the number ranges")} />;
  if (q.isError || !q.data) return partError(() => void q.refetch());
  const items = q.data.ranges ?? [];
  if (!items.length) return <EmptyState heading={t("No number range was read for this system. Read its configuration first.")} action={<Button variant="secondary" href={configHref}>{t("Open the configuration sync")}</Button>} />;
  const shared = items.flatMap((r) => r.overlaps.map((o) => ({ object: r.object, from: String(o.from), to: String(o.to) })));
  return (
    <div className="mx-col">
      <DataTable<RangeRow> label={t("Target number ranges")} rows={items} rowKey={(r) => `${r.object}:${r.NRRANGENR}:${r.EXTERNIND ?? ""}:${r.FROMNUMBER}`} height={320}
        columns={[
          { key: "o", label: t("Object"), sort: (r) => r.object, render: (r) => objectName(r.object) },
          { key: "r", label: t("Range"), render: (r) => <code className="mx-code">{r.NRRANGENR}</code> },
          { key: "x", label: t("Kind"), render: (r) => (r.EXTERNIND ? t("External") : t("Internal")) },
          { key: "f", label: t("From"), render: (r) => <code className="mx-code">{r.FROMNUMBER.replace(/^0+(?=\d)/, "")}</code> },
          { key: "to", label: t("To"), render: (r) => <code className="mx-code">{r.TONUMBER.replace(/^0+(?=\d)/, "")}</code> },
          { key: "i", label: t("Issued to"), render: (r) => <code className="mx-code">{String(r.issued_to ?? "").replace(/^0+(?=\d)/, "")}</code> },
          { key: "l", label: t("Left"), align: "end", sort: (r) => r.left ?? 0, render: (r) => (r.left == null ? "" : whole(r.left)) },
          { key: "rt", label: t("Per month"), align: "end", render: (r) => (r.rate == null ? t("No date to forecast from") : <span>{whole(r.rate)}<span className="mx-muted">{r.rate_basis === "nriv_delta" ? t(", from the counter") : t(", from creation dates")}</span></span>) },
          { key: "m", label: t("Months left now"), render: (r) => monthsBadge(r.months_left, r.rate) },
          { key: "ma", label: t("After the merge"), render: (r) => monthsBadge(r.months_left_after, r.rate) },
          { key: "in", label: t("Incoming"), align: "end", sort: (r) => r.incoming, render: (r) => whole(r.incoming) },
        ]} />
      {shared.length ? (
        <Card title={t("Ranges both sides draw from")}>
          <ul className="mx-col">{shared.map((s, i) => <li key={i}>{objectName(s.object)}: <code className="mx-code">{s.from.replace(/^0+(?=\d)/, "")}</code> {t("to")} <code className="mx-code">{s.to.replace(/^0+(?=\d)/, "")}</code></li>)}</ul>
        </Card>
      ) : null}
    </div>
  );
}

function useDecide(kind: "rules" | "overrides") {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: (v: { ids: string[]; decision: "confirm" | "reject" }) => (kind === "rules" ? decideMappingRules(v.ids, v.decision) : decideOverrides(v.ids, v.decision)),
    onSuccess: (r) => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(r.skipped.length ? t("{n} updated, {m} skipped. You cannot confirm your own proposal.", { n: r.updated, m: r.skipped.length }) : t("{n, plural, one {# decision recorded} other {# decisions recorded}}", { n: r.updated }), r.updated ? "good" : "info"); },
    onError: (e) => toast(errorSentence(e, t("The change was not saved.")), "bad"),
  });
}

/** The strategy per group, the exceptions per record, and the result of the safety check. */
export function MappingTab({ scenario, validation, onRun, hasRun }: { scenario: Scenario; validation: Validation | null; onRun: () => void; hasRun: boolean }) {
  const can = useCan();
  const sheet = useSheet();
  const rules = useQ(["key-rules", scenario.id], () => getMappingRules(scenario.id));
  const ovr = useQ(["key-overrides", scenario.id], () => getOverrides(scenario.id, { limit: 200 }));
  const decideR = useDecide("rules");
  const decideO = useDecide("overrides");
  const [picked, setPicked] = useState<string[]>([]);
  const approve = can("approve");
  if (!hasRun) return <NotRun onRun={onRun} can={can("analyse")} />;
  if (rules.isPending || ovr.isPending) return <Skeleton lines={5} label={t("Loading the mapping")} />;
  if (rules.isError || ovr.isError || !rules.data || !ovr.data) return partError(() => { void rules.refetch(); void ovr.refetch(); });
  const gate = (a: string) => (approve ? undefined : roleReason(a));
  return (
    <div className="mx-col">
      {validation ? (
        <Card title={t("Check of the mapping")}>
          {validation.ok ? <p role="status"><Badge tone="go">{t("The mapping is complete and safe")}</Badge></p> : (
            <ul className="mx-col">{validation.violations.map((v) => <li key={v.code}>{violationWords(v.code, v.count)}{v.examples.length ? <span className="mx-muted">{`: ${v.examples.slice(0, 5).join(", ")}`}</span> : null}</li>)}</ul>
          )}
        </Card>
      ) : null}
      <Card title={t("Strategy per group")}>
        {rules.data.items.length === 0 ? <EmptyState heading={t("No rule proposed")} body={t("Every group keeps its numbers, or no group has records.")} /> : (
          <DataTable<MappingRule> label={t("Mapping rules")} rows={rules.data.items} rowKey={(r) => r.id} height={260} selection="multi" selectedKeys={picked} onSelectedKeys={setPicked}
            bulkBar={(keys) => keys.length ? (
              <>
                <Button variant="primary" disabled={!approve || decideR.isPending} title={gate("approve")} onClick={() => decideR.mutate({ ids: keys, decision: "confirm" }, { onSuccess: () => setPicked([]) })}>{t("Confirm")}</Button>
                <Button variant="secondary" disabled={!approve || decideR.isPending} title={gate("approve")} onClick={() => decideR.mutate({ ids: keys, decision: "reject" }, { onSuccess: () => setPicked([]) })}>{t("Reject")}</Button>
              </>
            ) : null}
            columns={[
              { key: "o", label: t("Object"), render: (r) => objectName(r.object) },
              { key: "g", label: t("Group"), render: (r) => (r.group_value ? <FieldChip code={r.group_value} description="" /> : t("All groups")) },
              { key: "n", label: t("Records"), align: "end", render: (r) => whole(r.basis?.records ?? 0) },
              { key: "c", label: t("Collisions"), align: "end", render: (r) => whole(r.basis?.collisions ?? 0) },
              { key: "s", label: t("Strategy"), render: (r) => ruleWords(r) },
              { key: "st", label: t("Status"), render: (r) => <Badge tone={r.status === "confirmed" ? "go" : r.status === "rejected" ? "stop" : "watch"}>{r.status === "confirmed" ? t("Confirmed") : r.status === "rejected" ? t("Rejected") : t("Proposed")}</Badge> },
              { key: "a", label: "", render: (r) => <Button variant="ghost" disabled={!can("analyse")} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => sheet.open("key-rule", { scenarioId: scenario.id, rule: r })}>{t("Change")}</Button> },
            ]} />
        )}
      </Card>
      <Card title={t("Decisions on single numbers")}>
        {ovr.data.items.length === 0 ? <EmptyState heading={t("No decision on a single number")} body={t("Decide a number on the Collisions tab and it shows here.")} /> : (
          <DataTable<Override> label={t("Overrides")} rows={ovr.data.items} rowKey={(o) => o.id} height={220}
            columns={[
              { key: "o", label: t("Object"), render: (o) => objectName(o.object) },
              { key: "k", label: t("Source key"), render: (o) => <code className="mx-code">{o.source_key}</code> },
              { key: "d", label: t("Decision"), render: (o) => overrideLine(o) },
              { key: "w", label: t("From"), render: (o) => (o.origin === "forecast" ? t("The forecast") : o.origin === "merge" ? t("A merge in master data") : t("A steward")) },
              { key: "st", label: t("Status"), render: (o) => <Badge tone={o.status === "confirmed" ? "go" : o.status === "rejected" ? "stop" : "watch"}>{o.status === "confirmed" ? t("Confirmed") : o.status === "rejected" ? t("Rejected") : t("Proposed")}</Badge> },
              { key: "a", label: "", render: (o) => (o.status === "proposed" ? (
                <span className="mx-chips">
                  <Button variant="secondary" disabled={!approve || decideO.isPending} title={gate("approve")} onClick={() => decideO.mutate({ ids: [o.id], decision: "confirm" })}>{t("Confirm")}</Button>
                  <Button variant="ghost" disabled={!approve || decideO.isPending} title={gate("approve")} onClick={() => decideO.mutate({ ids: [o.id], decision: "reject" })}>{t("Reject")}</Button>
                </span>
              ) : null) },
            ]} />
        )}
      </Card>
    </div>
  );
}

/** Per segment table: keys on both sides, one side only, and the fields that differ most. */
export function SegmentsTab({ runId, onRun }: { runId?: string; onRun: () => void }) {
  const can = useCan();
  const [table, setTable] = useState<string | null>(null);
  const tabs = useQ(["key-segment-tables", runId ?? ""], () => getSegments(runId ?? "", { limit: 1 }), Boolean(runId));
  const keys = useQ(["key-segment-keys", runId ?? "", table ?? ""], () => getSegments(runId ?? "", { table: table ?? undefined, limit: 200 }), Boolean(runId && table));
  if (!runId) return <NotRun onRun={onRun} can={can("analyse")} />;
  if (tabs.isPending) return <Skeleton lines={5} label={t("Loading the segments")} />;
  if (tabs.isError || !tabs.data) return partError(() => void tabs.refetch());
  const tables = tabs.data.tables;
  if (!tables.length) return <EmptyState heading={t("No segment was compared")} body={t("Segments are compared for company code and plant merges.")} />;
  return (
    <div className="mx-col">
      <DataTable<SegmentRow> label={t("Segments")} rows={tables} rowKey={(r) => `${r.object ?? ""}:${r.source_system_id ?? ""}:${r.table}`} height={260} selected={table} onSelect={(r) => setTable(r.table)}
        columns={[
          { key: "t", label: t("Table"), render: (r) => <FieldChip code={r.table} description="" /> },
          { key: "b", label: t("On both sides"), align: "end", render: (r) => (r.comparable ? whole(r.both) : "") },
          { key: "s", label: t("Source only"), align: "end", render: (r) => (r.comparable ? whole(r.source_only) : "") },
          { key: "g", label: t("Target only"), align: "end", render: (r) => (r.comparable ? whole(r.target_only) : "") },
          { key: "f", label: t("Fields that differ most"), render: (r) => (r.comparable ? r.fields.slice(0, 3).map((f) => `${f.field} (${whole(f.differing)})`).join(", ") : r.reason ?? t("Not compared")) },
        ]} />
      {table ? (
        keys.isPending ? <Skeleton lines={3} label={t("Loading the keys")} />
          : keys.isError || !keys.data ? partError(() => void keys.refetch())
          : keys.data.items.length === 0 ? <EmptyState heading={t("No key to list")} />
          : <DataTable label={t("Keys of {table}", { table })} rows={keys.data.items} rowKey={(k) => `${k.source_system_id}:${k.side}:${k.key.join("|")}`} height={200}
              columns={[{ key: "k", label: t("Key"), render: (k) => <code className="mx-code">{k.key.join(" / ")}</code> }, { key: "s", label: t("Side"), render: (k) => (k.side === "both" ? t("Both") : k.side === "source" ? t("Source only") : t("Target only")) }]} />
      ) : null}
    </div>
  );
}

