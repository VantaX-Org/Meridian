"use client";

/** Noon line Load stage: the ink hero with the one primary action, the three dials and the Aletheia strip. */
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useLoadRuns } from "@/lib/api/next/load";
import { AletheiaInline, Button, Card, PageHeader, ScoreRing, useAletheia, useAletheiaScope } from "@/ui/kit";
import { Flow, useCrumbs } from "@/ui/screens/flow";
import { useHref } from "./common";
import { usePairLatest, usePairs } from "./hooks";
import { useLoadHeadline } from "./LoadD";

const STAGES = () => [t("Map"), t("Simulate"), t("Approve"), t("Move"), t("Reconcile")];

export function LoadStage() {
  useInterfaceLang();
  const href = useHref();
  const crumbs = useCrumbs();
  const chat = useAletheia();
  const { headline, objects } = useLoadHeadline();
  const runs = useLoadRuns();
  const pairs = usePairs();
  const first = pairs.data?.pairs[0];
  const latest = usePairLatest(first?.id ?? "");
  const scores = latest.data?.comparison?.scores ?? first?.last?.scores ?? null;
  const noGo = objects.filter((o) => o.status === "no_go");
  const at = scores?.actual != null ? 4 : objects.length > 0 && noGo.length === 0 ? 2 : (runs.data?.length ?? 0) > 0 ? 1 : 0;
  const na = t("Not scored");
  const dials = [
    { k: "source", label: t("Source"), note: t("The data as it sits in the old system."), v: scores?.source ?? null },
    { k: "projected", label: t("Projected"), note: scores?.projected_reason || t("The score the new system should reach once the fixes load."), v: scores?.projected ?? null },
    { k: "actual", label: t("Actual"), note: scores?.actual_reason || t("The score measured in the new system after the load."), v: scores?.actual ?? null },
  ];
  const fmt = (n: number | null) => (n === null ? na : String(Math.round(n * 10) / 10));

  useAletheiaScope({
    key: "load/stage",
    label: t("Asking about the move"),
    suggestions: [t("What blocks the move?")],
    answer: () => noGo.length
      ? { text: t("{n} objects are no-go. Load them after the objects they wait for.", { n: noGo.length }), evidence: noGo.slice(0, 5).map((o) => `${o.module} ${o.label}`) }
      : { text: t("No object blocks the move."), evidence: [] },
  });

  return (
    <>
      <PageHeader variant="stage" crumbs={crumbs("load")} title={headline}
        stepper={<Flow label={t("The move in five stages")} at={at} steps={STAGES()} />}
        lead={t("Move clean data into the new system, in the right order.")}
        actions={<Button variant="primary" size="xl" href={href("/load/go-live")} title={t("Open the go-live gates and approve the move")}>{t("Approve the move")}</Button>} />
      <Card title={t("Source, projected and actual")} sub={first ? t("From the paired systems comparison") : t("No paired comparison yet")}>
        <div className="mx-links">
          {dials.map((d) => (
            <figure key={d.k} data-k={d.k}>
              <ScoreRing value={d.v} label={d.label} naLabel={na} size={120} />
              <figcaption><strong>{d.label}</strong> <span className="mx-num">{fmt(d.v)}</span><br /><span className="mx-muted">{d.note}</span></figcaption>
            </figure>
          ))}
        </div>
      </Card>
      <AletheiaInline variant="strip" title={t("Aletheia")} scope={t("load")} question={null}
        empty={t("There is nothing to explain yet. Compare a source with its target first.")}
        answer={scores && (scores.source !== null || scores.actual !== null)
          ? [t("Source {s}, projected {p}, actual {a}.", { s: fmt(scores.source), p: fmt(scores.projected), a: fmt(scores.actual) })]
          : objects.length ? [t("{n} of {m} objects can load now.", { n: objects.length - noGo.length, m: objects.length })] : []}
        evidenceLabel={t("Evidence")} evidence={[]}
        actions={[
          { id: "order", label: t("Review the load order"), href: href("/load/plan"), title: t("Open the load order and its dependencies") },
          { id: "chat", label: t("Ask Aletheia more"), onClick: () => chat.setOpen(true), title: t("Open the chat scoped to the load") },
        ]}
        askLabel={t("Ask about the move")} askPlaceholder={t("Ask about the move")} askButton={t("Ask")} onAsk={(q) => void chat.ask(q)} />
    </>
  );
}
