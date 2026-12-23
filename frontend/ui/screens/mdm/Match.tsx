"use client";

import { useCrumbs, Flow, MDM_STEPS } from "@/ui/screens/flow";
import Link from "next/link";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { applyMatchCalibration, downloadConsolidationPack, markNotDuplicate, mergePair, proposeMerges } from "@/lib/api/v2/mdm";
import type { ReviewPair } from "@/lib/api/match-review";
import { bulkMergePairs, clearPairConstraint, getPairConstraints, matchTuningDryRun } from "@/lib/api/v2/mdm-extra";
import { describeField, describeTable } from "@/lib/v2/sap-fields";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useAcrossSystems, useConsolidationPack, useMatchCalibration, useMatchPairs } from "@/lib/v2/mdm-queries";
import { MergeImpact } from "./MergeImpact";
import { Button, Card, Confirm, DAsk, DGrid, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, KpiStrip, PageHeader, PairCompare, SeverityPill, Skeleton, StatTile, TabPanel, Tabs, useAletheiaScope, ExportMenu } from "@/ui/kit";
import type { Survivor } from "@/ui/kit/PairCompare";
import { alphaOut, whole } from "@/lib/v2/format";
import "./match.css";
import "../work/findings.css";
import { MatchBoard } from "./MatchBoard";
import { ClusterDetail } from "./ClusterDetail";
import { ClusterCompare } from "./ClusterCompare";
import { DEFAULT_DOMAIN, DomainSelect, codeText, day, pct, useAct, useHref } from "./shared";
import { roleReason, useCan } from "@/lib/permissions";

type Tab = "review" | "clusters" | "constraints" | "tuning" | "pack";
type Pending = null | { kind: "merge" | "dismiss"; pair: ReviewPair } | { kind: "bulk" } | { kind: "propose" } | { kind: "apply" } | { kind: "clear"; id: string } | { kind: "cmerge"; ids: string[]; survivor: string } | { kind: "cnot"; ids: string[] };
/** The record name beside a key: the name-like attribute the match compared, else what the key field means. */
const NAME_FIELD = /(^|-)(MAKTX|NAME1|NAME|DESCRIPTION|BU_SORT1)$/i;
const keyDesc = (p: ReviewPair, side: "a" | "b"): string | undefined => {
  const hit = p.explanation?.attributes.find((x) => NAME_FIELD.test(x.field));
  const v = hit ? (side === "a" ? hit.value_a : hit.value_b) : "";
  return v || describeField(p[side].split("=")[0]) || undefined;
};
const BAND_SEV = { auto_merge: "low", review: "medium", low: "info" } as const;

export function Match() {
  const can = useCan();
  const crumbs = useCrumbs();
  useInterfaceLang();
  const href = useHref();
  const fx = useFixture();
  const { act, busy } = useAct();
  const [domain, setDomain] = useState(DEFAULT_DOMAIN);
  const [tab, setTab] = useState<Tab>("review");
  const [pending, setPending] = useState<Pending>(null);
  const [reason, setReason] = useState("");
  const [minScore, setMinScore] = useState("90");
  const [open, setOpen] = useState<ReviewPair | null>(null);
  const [choice, setChoice] = useState<Record<string, Survivor | undefined>>({});
  const [cluster, setCluster] = useState<string | null>(null);
  const [dry, setDry] = useState<Awaited<ReturnType<typeof matchTuningDryRun>> | null>(null);
  const pairs = useMatchPairs(domain, 50);
  const across = useAcrossSystems(domain);
  const cons = useQuery({ queryKey: ["v2", "mdm", "constraints", fx, domain], queryFn: () => getPairConstraints(domain), staleTime: 30_000, retry: false });
  const cal = useMatchCalibration(domain);
  const pack = useConsolidationPack(domain);
  const list = pairs.data?.pairs ?? [];
  const cur = open && list.some((x) => x.id === open.id) ? open : list[0] ?? null;
  const bands = pairs.data?.bands;
  const th = pairs.data?.thresholds;

  useAletheiaScope({
    key: `mdm-match/${domain}`,
    label: t("Asking about match review"),
    suggestions: [t("Which pairs are safe to merge?"), t("Why is this pair scored high?")],
    answer: () => ({
      text: t("{n} pairs wait for a steward. Auto-merge starts at {a} and review at {r}.", { n: pairs.data?.total ?? 0, a: th ? pct(th.auto_merge) : t("n/a"), r: th ? pct(th.review_floor) : t("n/a") }),
      evidence: list.slice(0, 3).map((p) => `${p.a} / ${p.b}: ${pct(p.total)}`),
    }),
  });

  const close = () => { setPending(null); setReason(""); };
  const why = reason.trim();
  const run = async () => {
    const p = pending;
    close();
    if (!p) return;
    if (p.kind === "merge") await act(() => mergePair(p.pair.id, { survivor: p.pair.a, overrides: Object.fromEntries((p.pair.explanation?.attributes ?? []).filter((x) => choice[x.field] === "b").map((x) => [x.field, x.value_b])), reason: why || t("Merged by a steward") }), t("Pair merged"));
    else if (p.kind === "dismiss") await act(() => markNotDuplicate(p.pair.id, why || t("Not a duplicate")), t("Marked as not a duplicate"));
    else if (p.kind === "bulk") await act(() => bulkMergePairs({ min_score: Number(minScore) / 100, reason: why || t("Bulk merge by a steward"), domain }), (r) => t("{n} pairs merged", { n: r.merged }));
    else if (p.kind === "propose") await act(() => proposeMerges(list.slice(0, 20).map((x, i) => ({ match_score_id: x.id, priority: i + 1 }))), (r) => t("{n} merge decisions queued", { n: r.created.length }));
    else if (p.kind === "cmerge") await act(async () => { for (const id of p.ids) await mergePair(id, { survivor: p.survivor, overrides: {}, reason: why || t("Merged by a steward from the cluster compare") }); return p.ids.length; }, (n) => t("{n} pairs merged", { n }));
    else if (p.kind === "cnot") await act(async () => { for (const id of p.ids) await markNotDuplicate(id, why || t("Not the same company")); return p.ids.length; }, t("Marked as not a duplicate"));
    else if (p.kind === "clear") await act(() => clearPairConstraint(p.id, why || undefined), t("Constraint cleared"));
    else if (p.kind === "apply") await act(() => applyMatchCalibration({ domain, reason: why || t("Calibrated from steward decisions"), add_profile_rules: true }), (r) => t("{n} weights changed", { n: r.changed.length }));
  };
  const titles: Record<NonNullable<Pending>["kind"], string> = {
    merge: t("Merge this pair?"), dismiss: t("Mark this pair as not a duplicate?"), bulk: t("Merge every pair at or above the score?"),
    propose: t("Queue merge decisions for the top pairs?"), cmerge: t("Merge this cluster into its survivor?"), cnot: t("Mark this cluster as not the same company?"), apply: t("Apply the recommended weights?"), clear: t("Clear this pair constraint?"),
  };

  return (
    <>
      <PageHeader crumbs={crumbs("mdm",t("Match review"))} stepper={<Flow label={t("Master data journey")} at={0} steps={MDM_STEPS()} />}
        title={pairs.data ? t("{n} pairs of records look like the same thing. {a} are safe to merge.", { n: whole(pairs.data.total), a: whole(bands?.auto_merge ?? 0) }) : t("Match review")}
        lead={t("Meridian scores every candidate pair. Merge the safe ones, and decide the rest yourself.")}
        actions={<Link className="mx-linkbtn" href={href("/mdm/match-rules")}>{t("Match rules")}</Link>}
      />
      <div className="mx-col">
        <div className="mx-matchbar"><DomainSelect value={domain} onChange={setDomain} /></div>
        <DGrid>
          <Card title={t("Match score of candidate pairs")} sub={th ? t("Auto-merge from {a}, steward decides from {r}", { a: pct(th.auto_merge), r: pct(th.review_floor) }) : undefined}>
            {bands ? (
              <>
                <ul className="mx-hist" data-cols="3" aria-label={t("Match score of candidate pairs")}>
                  {([["low", t("Low"), bands.low], ["review", t("Steward decides"), bands.review], ["auto_merge", t("Safe to merge"), bands.auto_merge]] as const).map(([k, l, n]) => (
                    <li key={k} data-sure={k === "auto_merge" ? "" : undefined} title={`${l}: ${whole(n)}`}>
                      <span className="mx-hist-bar" style={{ blockSize: `${Math.max(2, (n / Math.max(1, bands.low, bands.review, bands.auto_merge)) * 100)}%` }} />
                      <span className="mx-hist-n">{whole(n)}</span>
                      <span className="mx-hist-l">{l}</span>
                    </li>
                  ))}
                </ul>
                <Button variant="primary" disabled={busy || !can("approve") || bands.auto_merge === 0 || !th} title={can("approve") ? t("Merge every pair at or above the auto-merge score") : roleReason("approve")} onClick={() => { if (th) { setMinScore(String(Math.round(th.auto_merge * 100))); setPending({ kind: "bulk" }); } }}>{t("Merge the {n} safe pairs", { n: whole(bands.auto_merge) })}</Button>
              </>
            ) : <Skeleton lines={4} label={t("Loading match pairs")} />}
          </Card>
          <Card title={t("Clusters to decide")} sub={t("Records linked across systems that are not merged yet")}>
            {(() => {
              const open = (across.data?.clusters ?? []).filter((c) => !c.merged).slice(0, 5);
              return open.length === 0 ? <EmptyState heading={t("No clusters to decide")} body={t("Every cluster across systems is merged.")} /> : (
                <ul className="mx-pkgs">
                  {open.map((c) => (
                    <li key={c.id}>
                      <span className="mx-pkg-n">{c.members.slice(0, 2).map((m) => alphaOut(m.key)).join(", ")}</span>
                      <span className="mx-pkg-s">{pct(c.best)}</span>
                      <span className="mx-pkg-c">{t("{n} records", { n: c.members.length })}</span>
                      <Button variant="secondary" title={t("Compare the records in this cluster")} onClick={() => { setTab("clusters"); setCluster(c.members.find((m) => m.golden_record_id)?.golden_record_id ?? null); }}>{t("Compare")}</Button>
                    </li>
                  ))}
                </ul>
              );
            })()}
          </Card>
          <DAsk scope={t("match review")} />
        </DGrid>
        <KpiStrip label={t("Match summary")} cells={[
          { label: t("Auto-merge band"), value: whole(bands?.auto_merge ?? 0), note: th ? t("from {s}", { s: pct(th.auto_merge) }) : undefined },
          { label: t("Review band"), value: whole(bands?.review ?? 0), note: th ? t("from {s}", { s: pct(th.review_floor) }) : undefined },
          { label: t("Low band"), value: whole(bands?.low ?? 0), note: th ? t("below {s}", { s: pct(th.review_floor) }) : t("Pairs too weak to review") },
          { label: t("Cross-system clusters"), value: whole(across.data?.clusters_total ?? 0), note: t("Golden records linked across systems") },
        ]} />
        <Tabs
          idBase="mdm-match"
          label={t("Match review sections")}
          value={tab}
          onChange={(v) => setTab(v as Tab)}
          items={[
            { id: "review", label: t("Review queue"), badge: whole(pairs.data?.total ?? 0) },
            { id: "clusters", label: t("Clusters"), badge: whole(across.data?.clusters_total ?? 0) },
            { id: "constraints", label: t("Constraints"), badge: whole(cons.data?.length ?? 0) },
            { id: "tuning", label: t("Tuning") },
            { id: "pack", label: t("Consolidation pack") },
          ]}
        />
        <TabPanel idBase="mdm-match" value={tab} className="mx-col">
        {tab === "review" && (
          pairs.isLoading ? <Skeleton lines={8} label={t("Loading match pairs")} /> : pairs.isError ? <ErrorState heading={t("Match pairs could not be loaded")} retryLabel={t("Try again")} onRetry={() => void pairs.refetch()} /> : list.length === 0 ? (
            <EmptyState heading={t("No pairs waiting")} body={t("Every candidate pair has a decision.")} />
          ) : (
            <>
              <Card
                title={t("Pairs for review")}
                sub={t("Review a pair to compare the two records and see why it scored as it did.")}
                action={<span className="mx-links">
                  <Field label={t("Minimum score (%)")}><Input value={minScore} onChange={(e) => setMinScore(e.target.value)} inputMode="decimal" /></Field>
                  <Button title={can("approve") ? undefined : roleReason("approve")} variant="secondary" disabled={busy || !(Number(minScore) > 0 && Number(minScore) <= 100) || !can("approve")} onClick={() => setPending({ kind: "bulk" })}>{t("Bulk merge")}</Button>
                  <Button title={can("approve") ? undefined : roleReason("approve")} variant="secondary" disabled={busy || !can("approve")} onClick={() => setPending({ kind: "propose" })}>{t("Propose merges")}</Button>
                </span>}
              >
                <DataTable<ReviewPair>
                  id="match-pairs"
                  label={t("Pairs for review")}
                  rows={list}
                  rowKey={(p) => p.id}
                  selected={cur?.id}
                  onSelect={(p) => { setOpen(p); setChoice({}); }}
                  columns={[
                    { key: "a", label: t("Record A"), render: (p) => <span title={p.a}><FieldChip code={alphaOut(p.a)} description={keyDesc(p, "a")} /></span> },
                    { key: "b", label: t("Record B"), render: (p) => <span title={p.b}><FieldChip code={alphaOut(p.b)} description={keyDesc(p, "b")} /></span> },
                    { key: "s", label: t("Score"), align: "end", sort: (p) => p.total, render: (p) => pct(p.total) },
                    { key: "band", label: t("Band"), render: (p) => <SeverityPill sev={BAND_SEV[p.band]} label={p.band === "auto_merge" ? t("Auto-merge") : p.band === "review" ? t("Review") : t("Low")} /> },
                    { key: "c", label: t("Constraint"), render: (p) => codeText(p.constraint) },
                    {
                      key: "x", label: t("Decision"), render: (p) => p.same_cluster ? t("Already merged") : (
                        <span className="mx-links">
                          <Button variant="secondary" onClick={() => { setOpen(p); setChoice({}); }}>{t("Review")}</Button>
                          <Button title={can("approve") ? undefined : roleReason("approve")} variant="ghost" disabled={busy || !can("approve")} onClick={() => setPending({ kind: "dismiss", pair: p })}>{t("Not a duplicate")}</Button>
                          {p.a_record_id ? <Button variant="ghost" href={href(`/mdm/match/${p.a_record_id}`)}>{t("Cluster")}</Button> : null}
                        </span>
                      ),
                    },
                  ]}
                />
              </Card>
              {cur && (
                <Card
                  title={t("Review {a} and {b}", { a: alphaOut(cur.a), b: alphaOut(cur.b) })}
                  sub={cur.explanation ? t("Scored {s}. Rule fired: {r}", { s: pct(cur.total), r: cur.explanation.fired }) : t("Scored {s}", { s: pct(cur.total) })}
                  action={cur.same_cluster ? undefined : <Button title={can("approve") ? undefined : roleReason("approve")} variant="primary" disabled={busy || !can("approve")} onClick={() => setPending({ kind: "merge", pair: cur })}>{t("Merge")}</Button>}
                >
                  {cur.explanation ? (
                    <div className="mx-col">
                      <PairCompare
                        headA={`${alphaOut(cur.a)} ${keyDesc(cur, "a") ?? ""}`.trim()}
                        headB={`${alphaOut(cur.b)} ${keyDesc(cur, "b") ?? ""}`.trim()}
                        differsLabel={t("Differs")}
                        blankLabel={t("Blank")}
                        pickLabel={(label, side) => t("Keep {field} from record {side}", { field: label, side: side.toUpperCase() })}
                        fields={cur.explanation.attributes.map((x) => ({ field: x.field, label: describeField(x.field) ? `${x.field} ${describeField(x.field)}` : x.field, a: x.value_a, b: x.value_b }))}
                        choice={choice}
                        onChoose={(f, side) => setChoice((c) => ({ ...c, [f]: side }))}
                      />
                      <DataTable
                        label={t("Score by field")}
                        rows={cur.explanation.attributes}
                        rowKey={(x) => x.field}
                        columns={[
                          { key: "f", label: t("Field"), render: (x) => <FieldChip code={x.field} description={describeField(x.field) ?? undefined} /> },
                          { key: "sim", label: t("Similarity"), align: "end", render: (x) => (x.similarity === null ? t("n/a") : pct(x.similarity)) },
                          { key: "w", label: t("Weight"), align: "end", render: (x) => x.weight },
                          { key: "c", label: t("Contribution"), align: "end", render: (x) => x.contribution },
                          { key: "why", label: t("Reason"), render: (x) => x.reason ?? (x.skipped ? t("Skipped") : x.threshold_met === false ? t("Below its threshold") : t("Compared")) },
                        ]}
                      />
                    </div>
                  ) : <EmptyState heading={t("No explanation stored for this pair")} body={t("Run matching again to store why these two records match.")} />}
                </Card>
              )}
            </>
          )
        )}
        {tab === "clusters" && <MatchBoard domain={domain} />}
        {tab === "clusters" && (
          <ClusterCompare
            key={domain}
            domain={domain}
            clusters={(across.data?.clusters ?? []).filter((c) => !c.merged)}
            busy={busy}
            onMerge={(ids, survivor) => setPending({ kind: "cmerge", ids, survivor })}
            onNotSame={(ids) => setPending({ kind: "cnot", ids })}
            onSideBySide={(id) => { const x = list.find((q) => q.id === id); if (x) { setOpen(x); setChoice({}); } setTab("review"); }}
          />
        )}
        {tab === "clusters" && (
          <Card title={t("Cross-system clusters")} sub={t("Duplicates whose records sit in different connected systems.")}>
            {across.isError ? <ErrorState heading={t("Cross-system clusters could not be loaded")} retryLabel={t("Try again")} onRetry={() => void across.refetch()} /> : (across.data?.clusters ?? []).length === 0 ? <EmptyState heading={t("No cross-system clusters")} body={t("Run matching on at least two systems to find clusters across them.")} /> : (
              <DataTable
                label={t("Cross-system clusters")}
                rows={across.data?.clusters ?? []}
                rowKey={(c) => c.id}
                columns={[
                  { key: "m", label: t("Records"), render: (c) => c.members.map((m) => m.key).join(", ") },
                  { key: "s", label: t("Systems"), render: (c) => Array.from(new Set(c.members.map((m) => m.system_name ?? m.system_id ?? ""))).join(", ") },
                  { key: "p", label: t("Pairs"), align: "end", render: (c) => c.pairs },
                  { key: "b", label: t("Best score"), align: "end", sort: (c) => c.best, render: (c) => pct(c.best) },
                  { key: "st", label: t("State"), render: (c) => (c.merged ? t("Merged") : t("Open")) },
                  { key: "g", label: t("Graph"), render: (c) => { const g = c.members.find((m) => m.golden_record_id)?.golden_record_id; return g ? <><Button variant="ghost" onClick={() => setCluster(g)}>{t("Cluster detail")}</Button><Button variant="ghost" href={href(`/mdm/match/${g}`)}>{t("Open graph")}</Button></> : ""; } },
                ]}
              />
            )}
            <ClusterDetail domain={domain} goldenId={cluster} onClose={() => setCluster(null)} />
          </Card>
        )}
        {tab === "constraints" && (
          <Card title={t("Pair constraints")} sub={t("Pairs a steward decided. Clear one to offer it again.")}>
            {cons.isError ? <ErrorState heading={t("Pair constraints could not be loaded")} retryLabel={t("Try again")} onRetry={() => void cons.refetch()} /> : (cons.data ?? []).length === 0 ? <EmptyState heading={t("No pair constraints")} body={t("Add a must-link or cannot-link to control how two records match.")} /> : (
              <DataTable
                label={t("Pair constraints")}
                rows={cons.data ?? []}
                rowKey={(c) => c.id}
                columns={[
                  { key: "a", label: t("Record A"), render: (c) => <FieldChip code={c.key_lo} /> },
                  { key: "b", label: t("Record B"), render: (c) => <FieldChip code={c.key_hi} /> },
                  { key: "k", label: t("Kind"), render: (c) => codeText(c.kind) },
                  { key: "r", label: t("Reason"), render: (c) => c.reason ?? "" },
                  { key: "d", label: t("Decided"), render: (c) => day(c.created_at) },
                  { key: "x", label: t("Action"), render: (c) => <Button title={can("approve") ? undefined : roleReason("approve")} variant="ghost" disabled={busy || !can("approve")} onClick={() => setPending({ kind: "clear", id: c.id })}>{t("Clear")}</Button> },
                ]}
              />
            )}
          </Card>
        )}
        {tab === "tuning" && (
          <>
            <Card
              title={t("Calibration from steward decisions")}
              sub={cal.data ? t("{a} accepted and {r} rejected decisions. At least {m} are needed.", { a: cal.data.accepted, r: cal.data.rejected, m: cal.data.min_decisions }) : undefined}
              action={<Button title={can("approve") ? undefined : roleReason("approve")} variant="secondary" disabled={busy || cal.data?.status !== "ready" || !can("approve")} onClick={() => setPending({ kind: "apply" })}>{t("Apply recommended weights")}</Button>}
            >
              {cal.isLoading ? <Skeleton lines={4} label={t("Loading calibration")} /> : cal.isError ? <ErrorState heading={t("Calibration could not be loaded")} retryLabel={t("Try again")} onRetry={() => void cal.refetch()} /> :  (cal.data?.fields ?? []).length === 0 ? <EmptyState heading={t("No calibration data yet")} body={t("Decide more pairs so Meridian can learn the weights.")} /> : (
                <DataTable
                  label={t("Calibration by field")}
                  rows={cal.data?.fields ?? []}
                  rowKey={(x) => x.field}
                  columns={[
                    { key: "f", label: t("Field"), render: (x) => <FieldChip code={x.field} description={describeField(x.field) ?? undefined} /> },
                    { key: "m", label: t("Agrees when same"), align: "end", render: (x) => pct(x.m) },
                    { key: "u", label: t("Agrees when different"), align: "end", render: (x) => pct(x.u) },
                    { key: "c", label: t("Weight now"), align: "end", render: (x) => x.current_weight },
                    { key: "r", label: t("Recommended"), align: "end", render: (x) => x.recommended_weight },
                  ]}
                />
              )}
            </Card>
            <Card title={t("Dry run")} sub={t("Show what the current settings would do to every pair. Nothing is saved.")} action={<Button variant="secondary" disabled={busy} title={busy ? t("Wait for the last action to finish.") : undefined} onClick={async () => { await act(async () => { const r = await matchTuningDryRun({ domain, auto_merge: th?.auto_merge, review_floor: th?.review_floor }); setDry(r); return r; }, t("Dry run finished")); }}>{t("Run dry run")}</Button>}>
              {dry ? (
                <dl className="mx-tiles">
                  <StatTile label={t("Pairs newly linked")} value={dry.pairs_newly_linked} note={t("Pairs the current settings would link")} />
                  <StatTile label={t("Pairs unlinked")} value={dry.pairs_unlinked} note={t("Linked pairs the current settings would split")} />
                  <StatTile label={t("Clusters before")} value={dry.clusters_before} note={t("Golden records today")} />
                  <StatTile label={t("Clusters after")} value={dry.clusters_after} note={t("Golden records after the dry run")} />
                </dl>
              ) : <p className="mx-muted">{t("Run the dry run to see the effect.")}</p>}
            </Card>
          </>
        )}
        {tab === "pack" && (
          <Card
            title={t("Consolidation pack")}
            sub={pack.data ? t("{m} merged records into {s} survivors.", { m: pack.data.merged, s: pack.data.survivors }) : undefined}
            action={<span className="mx-links">
              <ExportMenu label={t("Download pack")} disabled={busy} tip={busy ? t("Wait for the last action to finish.") : undefined} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "csv", label: t("CSV") }]} onExport={(f) => downloadConsolidationPack(domain, f as "csv" | "xlsx")} />
            </span>}
          >
            {pack.isError ? <ErrorState heading={t("The consolidation pack could not be loaded")} retryLabel={t("Try again")} onRetry={() => void pack.refetch()} /> : (pack.data?.rows ?? []).length === 0 ? <EmptyState heading={t("Nothing merged yet")} body={t("The pack lists the records that retire once pairs are merged.")} /> : (
              <DataTable
                label={t("Consolidation pack")}
                rows={(pack.data?.rows ?? []).map((r, i) => ({ ...r, i }))}
                rowKey={(r) => String(r.i)}
                columns={[
                  { key: "l", label: t("Retired record"), render: (r) => <FieldChip code={r.loser_key} /> },
                  { key: "s", label: t("Survivor"), render: (r) => <FieldChip code={r.survivor_key} /> },
                  { key: "t", label: t("Table"), render: (r) => (r.table ? <FieldChip code={r.table} description={describeTable(r.table) ?? undefined} /> : "") },
                  { key: "f", label: t("Field"), render: (r) => (r.field ? <FieldChip code={r.field} description={describeField(r.table ? `${r.table}-${r.field}` : r.field) ?? undefined} /> : "") },
                  { key: "v", label: t("Value"), render: (r) => r.value ?? (r.field ? t("Your own status value") : "") },
                  { key: "a", label: t("Action"), render: (r) => codeText(r.action) },
                ]}
              />
            )}
          </Card>
        )}
        </TabPanel>
      </div>
      <Confirm
        open={pending !== null}
        title={pending ? titles[pending.kind] : ""}
        confirmLabel={t("Confirm")}
        cancelLabel={t("Cancel")}
        danger={pending?.kind === "merge" || pending?.kind === "bulk" || pending?.kind === "cmerge"}
        onConfirm={run}
        onCancel={close}
      >
        {pending?.kind === "merge" ? <MergeImpact domain={domain} survivor={pending.pair.a} merged={pending.pair.b} /> : null}
        <Field label={t("Reason")}><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Confirm>
    </>
  );
}
