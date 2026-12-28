"use client";

/**
 * Carry-forward figures and replays of one run. A replay runs the rules again on the stored data of the run and says
 * whether the result is the same byte for byte; when it cannot say so, it names why.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { getCarryForward } from "@/lib/api/v2/ledger";
import { downloadReplayPart, getReplayDiff, getReplays, type DiffChange, type DiffKind, type Replay, type ReplayDiffItem, type ReplayDiffLine, type ReplayPart, type ReplayReason } from "@/lib/api/v2/replay";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Badge, Button, Card, Chip, DataTable, EmptyState, ErrorState, ExportMenu, FieldChip, Skeleton, StatTile } from "@/ui/kit";

const notFound = (e: unknown) => (e as { response?: { status?: number } } | null)?.response?.status === 404;

/** Decisions carried, reopened and not tied to values. Hidden for a run that predates tracking. */
export function CarryStats({ id }: { id: string }) {
  const fx = useFixture();
  const router = useRouter();
  const q = useQuery({ queryKey: ["v2", "carry-forward", id, fx], queryFn: () => getCarryForward(id), retry: false });
  if (q.isPending) return <Skeleton lines={2} label={t("Loading the carried decisions")} />;
  if (q.isError && notFound(q.error)) return null;
  if (q.isError || !q.data) return <ErrorState heading={t("The carried decisions could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const c = q.data;
  const shadow = c.mode === "shadow";
  return (
    <section className="mx-col" aria-label={t("Decisions in this run")}>
      <p className="mx-cap" data-mode={c.mode}>
        {shadow ? t("Shadow: nothing was changed") : c.mode === "on" ? t("Carry-forward is on") : t("Carry-forward is off")}
      </p>
      <dl className="mx-tiles">
        <StatTile label={t("Decisions carried")} value={c.carried} note={shadow ? t("Would stay signed off") : t("Stay signed off, values unchanged")} />
        <StatTile label={t("Reopened")} value={c.reopened} note={shadow ? t("Would be reopened") : t("Values changed, so a second look is needed")}
          {...(c.reopened > 0 ? { onSelect: () => router.push(withFixture(`/work/queues?review=input_changed&run=${encodeURIComponent(id)}`, fx)), title: t("Open the decisions reopened in this run") } : {})} />
        <StatTile label={t("Not tied to values")} value={c.unanchored} note={t("Made before values were tracked")} />
      </dl>
    </section>
  );
}

const reasonText = (r: ReplayReason): string =>
  r === "engine_version" ? t("engine build changed") : r === "erasure_applied" ? t("records erased since") : r === "inputs_reconstructed" ? t("rules predate tracking")
    : r === "shared_files" ? t("shared rule files changed") : t("today's rules");
const digest = (s: string | null) => (s ? <code className="mx-code" title={s}>{s.slice(0, 12)}</code> : null);

function Result({ r }: { r: Replay }) {
  if (r.status === "queued" || r.status === "running") return <Badge tone="info">{r.status === "queued" ? t("Waiting") : t("Running")}</Badge>;
  if (r.status === "failed") return <span><Badge tone="stop">{t("Failed")}</Badge> {r.error ?? ""}</span>;
  const d = r.diff;
  const changed = d ? d.findings_changed + (d.records_changed ?? 0) : 0;
  const diff = d ? t("{a} findings new, {b} gone, {c} records new, {d} gone", { a: d.findings_new, b: d.findings_gone, c: d.records_new, d: d.records_gone })
    + (changed > 0 ? `, ${t("{n} changed", { n: changed })}` : "") : "";
  const reasons = (r.guarantee.reasons ?? []).map(reasonText).join(", ");
  return (
    <span className="mx-col">
      {r.matches_original ? <span>{t("Identical to the original run")} {digest(r.result_sha256)}</span>
        : r.guarantee.byte_exact === false && reasons ? <span>{t("Not comparable: {reason}", { reason: reasons })}</span>
        : <span>{t("Differs from the original run: {diff}", { diff })}</span>}
      {!r.matches_original && r.guarantee.byte_exact === false && reasons && diff ? <span className="mx-muted">{diff}</span> : null}
      <span><Badge tone={r.guarantee.byte_exact ? "go" : "watch"}>{r.guarantee.byte_exact ? t("Byte for byte") : t("Not byte for byte")}</Badge></span>
    </span>
  );
}

/** The line a diff item stands for: the replay's when it has one, else the original's (a record that is gone). */
const line = (x: ReplayDiffItem): ReplayDiffLine => (x.replay ?? x.original) as ReplayDiffLine;

const PARTS: { id: ReplayPart; label: () => string }[] = [
  { id: "findings", label: () => t("Findings file") }, { id: "records", label: () => t("Records file") }, { id: "worklist", label: () => t("Work list file") },
];

function Differences({ replay, onClose }: { replay: Replay; onClose: () => void }) {
  const fx = useFixture();
  const [kind, setKind] = useState<DiffKind>("findings");
  const [change, setChange] = useState<DiffChange>("new");
  const ruleText = useRuleText();
  const q = useQuery({ queryKey: ["v2", "replay-diff", replay.id, kind, change, fx], queryFn: () => getReplayDiff(replay.id, kind, change) });
  const chips = (
    <span className="mx-chips">
      {(["findings", "records"] as const).map((k) => <Chip key={k} selected={kind === k} onClick={() => setKind(k)}>{k === "findings" ? t("Findings") : t("Records")}</Chip>)}
      {(["new", "gone", "changed"] as const).filter((c) => kind === "findings" || c !== "changed").map((c) => <Chip key={c} selected={change === c} onClick={() => setChange(c)}>{c === "new" ? t("New") : c === "gone" ? t("Gone") : t("Changed")}</Chip>)}
    </span>
  );
  return (
    <Card title={t("Differences from the original run")} action={<Button variant="ghost" onClick={onClose}>{t("Close")}</Button>}>
      {chips}
      {q.isPending ? <Skeleton lines={3} label={t("Loading the differences")} />
        : q.isError ? <ErrorState heading={t("The differences could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : q.data.items.length === 0 ? <EmptyState heading={t("No difference here")} body={t("Nothing in this view differs from the original run.")} />
        : (
          <DataTable<ReplayDiffItem> label={t("Differences from the original run")} rows={q.data.items} rowKey={(x) => x.key.join("|")} height={280}
            columns={[
              { key: "o", label: t("Object"), render: (x) => { const m = line(x).module; return m ? moduleText(m) : ""; } },
              { key: "c", label: t("Rule"), render: (x) => <FieldChip code={line(x).check_id} description={ruleText(line(x).check_id)} /> },
              { key: "r", label: t("Record"), render: (x) => { const k = line(x).record_key; return k ? <code className="mx-code">{k}</code> : ""; } },
            ]} />
        )}
    </Card>
  );
}

/** The replays of one run, newest first. `purged` disables nothing here; the action that starts one reads the manifest. */
export function Replays({ id }: { id: string }) {
  const fx = useFixture();
  const [open, setOpen] = useState<Replay | null>(null);
  const q = useQuery({
    queryKey: ["v2", "replays", id, fx], queryFn: () => getReplays(id),
    refetchInterval: (s) => ((s.state.data?.items ?? []).some((r) => r.status === "queued" || r.status === "running") ? 4000 : false),
  });
  const rows = (q.data?.items ?? []).filter((r) => r.kind === "replay");
  return (
    <Card title={t("Replays")} sub={t("Run the rules again on the stored data of this run.")}>
      {q.isPending ? <Skeleton lines={3} label={t("Loading replays")} />
        : q.isError ? <ErrorState heading={t("The replays could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : rows.length === 0 ? <EmptyState heading={t("This run has not been replayed")} body={t("A replay runs rules again on the stored data of this run and proves whether the result is the same.")} />
        : (
          <DataTable<Replay> label={t("Replays")} rows={rows} rowKey={(r) => r.id} height={280}
            columns={[
              { key: "w", label: t("When"), sort: (r) => r.created_at, render: (r) => formatDate(r.created_at, "datetime") },
              { key: "u", label: t("Who"), render: (r) => r.requested_by_label ?? "" },
              { key: "r", label: t("Rules"), render: (r) => (r.rules === "as_run" ? t("As they were in this run") : t("Today's rules")) },
              { key: "x", label: t("Result"), render: (r) => <Result r={r} /> },
              { key: "a", label: "", render: (r) => (r.status === "done" ? (
                <span className="mx-links">
                  <Button variant="ghost" onClick={() => setOpen(r)}>{t("See differences")}</Button>
                  <ExportMenu label={t("Download")} formats={PARTS.map((p) => ({ id: p.id, label: p.label() }))} onExport={(f) => downloadReplayPart(r.id, f as ReplayPart)} />
                </span>
              ) : null) },
            ]} />
        )}
      {open ? <Differences replay={open} onClose={() => setOpen(null)} /> : null}
    </Card>
  );
}
