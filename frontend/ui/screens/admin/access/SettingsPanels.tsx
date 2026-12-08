"use client";

import { useState } from "react";
import { Button, Card, Code, Confirm, DataTable, FileDrop } from "@/ui/kit";
import { Num, useAct, useSync } from "../common";
import { saveDqsWeights } from "@/lib/api/v2/admin";
import { exportBundle, importBundle, type BundleDiff } from "@/lib/api/v2/roles";
import { labelText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import type { DimensionScores } from "@/types/api";

const DIMS = ["completeness", "accuracy", "consistency", "timeliness", "uniqueness", "validity"] as const;
/** api/services/scoring.py DEFAULT_WEIGHTS on the 100 scale PATCH /settings/dqs-weights takes. */
const DEFAULTS: DimensionScores = { completeness: 25, accuracy: 25, consistency: 20, timeliness: 10, uniqueness: 10, validity: 10 };
const sumOf = (w: DimensionScores) => DIMS.reduce((n, d) => n + (Number(w[d]) || 0), 0);

/** The six DQS dimension weights (PATCH /settings/dqs-weights). The API refuses unless they sum to 100. */
export function DqsWeightsPanel({ saved, edit }: { saved: DimensionScores | null; edit: boolean }) {
  const { run, busy } = useAct();
  const [w, setW] = useState<DimensionScores>(saved ?? DEFAULTS);
  useSync(saved, (v) => setW(v ?? DEFAULTS));
  const total = Math.round(sumOf(w) * 100) / 100;
  const ok = Math.abs(total - 100) <= 0.01;
  return (
    <Card title={t("DQS weights")} sub={saved ? t("How much each dimension counts in the data quality score.") : t("No weights are saved; the default weights are shown.")}>
      <form className="mx-col" onSubmit={(e) => { e.preventDefault(); if (ok) void run(() => saveDqsWeights(w), t("DQS weights saved."), ["settings"]); }}>
        {DIMS.map((d) => <Num key={d} label={labelText(d)} value={w[d]} max={100} onChange={(v) => setW({ ...w, [d]: v })} />)}
        <p className={ok ? "mx-muted" : undefined} role={ok ? undefined : "alert"} data-testid="dqs-sum">
          {ok ? t("The weights add up to {n}.", { n: total }) : t("The weights add up to {n}. They must add up to 100.", { n: total })}
        </p>
        {edit && <div className="mx-links"><Button variant="primary" type="submit" disabled={busy || !ok} title={busy ? t("Working…") : !ok ? t("The weights must add up to 100.") : t("Save these settings")}>{t("Save")}</Button></div>}
      </form>
    </Card>
  );
}

/** Download this tenant's configuration as one JSON file, or load one: a dry run shows the changes, then a confirm applies them. */
export function BundlePanel({ edit }: { edit: boolean }) {
  const { run, busy } = useAct();
  const [bundle, setBundle] = useState<unknown>(null);
  const [name, setName] = useState("");
  const [bad, setBad] = useState("");
  const [diff, setDiff] = useState<BundleDiff | null>(null);
  const [asking, setAsking] = useState(false);
  const reset = () => { setBundle(null); setName(""); setDiff(null); setAsking(false); };
  const pick = async (f: File | null) => {
    reset();
    setBad("");
    if (!f) return;
    let parsed: unknown;
    try { parsed = JSON.parse(await f.text()); } catch { setBad(t("{name} is not a JSON file.", { name: f.name })); return; }
    setName(f.name);
    setBundle(parsed);
    const d = await run(() => importBundle(parsed, true), t("Bundle checked. Nothing is changed yet."));
    if (d) setDiff(d);
  };
  const apply = async () => {
    setAsking(false);
    const d = await run(() => importBundle(bundle, false), t("Bundle applied."), ["settings"]);
    if (d) reset();
  };
  const rows = diff ? Object.entries(diff.sections).map(([section, v]) => ({ section, ...v })) : [];
  return (
    <Card title={t("Configuration bundle")} sub={t("Copy settings, mappings and waves from one tenant to another as one JSON file.")}
      action={<Button variant="secondary" disabled={busy} title={busy ? t("Working…") : t("Download the configuration bundle")} onClick={() => void run(() => exportBundle(), t("Configuration bundle downloaded."))}>{t("Download bundle")}</Button>}>
      {edit && (
        <div className="mx-col">
          <FileDrop accept=".json,application/json" label={t("Load a bundle")} status={bad || name || t("Drop a bundle file here or choose one. You see the changes before anything is applied.")} onFile={(f) => void pick(f)} />
          {diff && (
            <>
              <p>{t("{add} to add, {change} to change, {same} unchanged, {kept} kept.", { ...diff.totals })}</p>
              <DataTable label={t("Bundle changes")} rows={rows} rowKey={(r) => r.section}
                columns={[
                  { key: "section", label: t("Section"), render: (r) => <Code code={r.section} description={labelText(r.section)} /> },
                  { key: "add", label: t("Add"), align: "end", render: (r) => r.add },
                  { key: "change", label: t("Change"), align: "end", render: (r) => r.change },
                  { key: "same", label: t("Unchanged"), align: "end", render: (r) => r.same },
                  { key: "kept", label: t("Kept"), align: "end", render: (r) => r.kept },
                ]} />
              <div className="mx-links">
                <Button variant="primary" disabled={busy || diff.totals.add + diff.totals.change === 0} title={busy ? t("Working…") : diff.totals.add + diff.totals.change === 0 ? t("Nothing to apply. The bundle matches this tenant.") : t("Apply the bundle to this tenant")} onClick={() => setAsking(true)}>{t("Apply bundle")}</Button>
                <Button variant="ghost" onClick={reset}>{t("Cancel")}</Button>
              </div>
            </>
          )}
        </div>
      )}
      <Confirm open={asking} danger title={t("Apply this bundle?")} confirmLabel={t("Apply bundle")} cancelLabel={t("Cancel")} onConfirm={() => void apply()} onCancel={() => setAsking(false)}>
        <p>{t("{add} items are added and {change} are changed in this tenant. This cannot be undone from here.", { add: diff?.totals.add ?? 0, change: diff?.totals.change ?? 0 })}</p>
      </Confirm>
    </Card>
  );
}
