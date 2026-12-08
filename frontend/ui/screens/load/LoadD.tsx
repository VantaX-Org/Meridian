"use client";

/** Design D top of Load: the load order, the reconciliation of the last load and the Aletheia card. */
import { exportComparison } from "@/lib/api/v2/compare";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Card, DAsk, DGrid, EmptyState, ExportMenu, FieldChip } from "@/ui/kit";
import { compactCount } from "../object/format";
import { humanize, useHref } from "./common";
import { LoadDepth } from "./LoadDepth";
import { useLoadPlan, usePairLatest, usePairs } from "./hooks";
import "./load-d.css";

export function useLoadHeadline() {
  const plan = useLoadPlan();
  const objects = plan.data?.objects ?? [];
  const ready = objects.filter((o) => o.status === "go").length;
  const headline = plan.isLoading || plan.isError || objects.length === 0
    ? t("Load")
    : t("{n} objects are past the 85 gate and can load. {m} are still being cleaned.", { n: ready, m: objects.length - ready });
  return { headline, objects };
}

export function LoadD({ scope }: { scope: string }) {
  useInterfaceLang();
  const href = useHref();
  const { objects } = useLoadHeadline();
  const pairs = usePairs();
  const first = pairs.data?.pairs[0];
  const latest = usePairLatest(first?.id ?? "");
  const cmp = latest.data?.comparison ?? null;
  const s = cmp?.summary ?? first?.last?.summary ?? null;
  const sorted = [...objects].sort((a, b) => a.step - b.step);
  const rows = s ? [
    { k: "sent", label: t("Sent"), n: s.in_source },
    { k: "ok", label: t("Loaded matching"), n: s.matched },
    { k: "diff", label: t("Value differs"), n: s.differing_fields },
    { k: "miss", label: t("Missing in the target"), n: s.missing_in_target },
    { k: "extra", label: t("Unexpected in the target"), n: s.extra_in_target },
  ] : [];
  const max = Math.max(1, ...rows.map((r) => r.n));
  return (
    <DGrid>
      <Card title={t("Load order")} sub={t("Order set by dependencies")}>
        {sorted.length === 0 ? <EmptyState heading={t("No load order yet")} body={t("Analyse an object first.")} /> : (
          <ol className="mx-ld-order">
            {sorted.map((o) => {
              const waits = o.blocked_by.map((m) => sorted.find((x) => x.module === m)?.label || humanize(m));
              return (
                <li key={o.module} data-status={o.status}>
                  <span className="mx-num">{o.step}</span>
                  <span>{o.label || humanize(o.module)} <FieldChip code={o.anchor} description={o.anchor_text || undefined} /></span>
                  <span className="mx-muted">{waits.length ? t("Waits for {x}", { x: waits.join(", ") }) : o.status === "go" ? t("Ready to load") : ""}</span>
                </li>
              );
            })}
          </ol>
        )}
        <Button variant="secondary" href={href("/load/plan")} title={t("Open the full load order")}>{t("Open the load order")}</Button>
      </Card>
      <Card title={t("Reconciliation of the last load")}>
        {!s ? <EmptyState heading={t("Not compared yet")} body={t("Run a comparison to see the differences.")} /> : (
          <>
            <ul className="mx-ld-bars">
              {rows.map((r) => (
                <li key={r.k}><span>{r.label}</span><span className="mx-ld-bar" data-k={r.k}><i style={{ inlineSize: `${(r.n / max) * 100}%` }} /></span><span className="mx-num">{compactCount(r.n)}</span></li>
              ))}
            </ul>
            <ExportMenu label={t("Reconciliation .xlsx")} disabled={!cmp} tip={cmp ? undefined : t("Run a comparison first.")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={async () => { if (cmp) await exportComparison(cmp.id, "xlsx", {}); }} />
          </>
        )}
      </Card>
      <DAsk scope={scope} />
      <LoadDepth />
    </DGrid>
  );
}
