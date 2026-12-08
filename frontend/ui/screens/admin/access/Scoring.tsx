"use client";

import { useState } from "react";
import { fixed } from "@/lib/v2/format";
import Link from "next/link";
import { ActionMenu, Button, Card, Code, Confirm, DataTable, EmptyState, Field, Input, ScoreRuler, Select, type Column } from "@/ui/kit";
import { Frame, Num, useAct, useCan, useSectionChat, useSync } from "../common";
import { useCostFeatures, useCostModel, useQualityThresholds, useScoring } from "@/lib/v2/admin-queries";
import { deleteQualityThreshold, putQualityThreshold, putScoring, type QualityBands } from "@/lib/api/v2/admin";
import type { ScoringConfig } from "@/lib/api/settings";
import { labelText, moduleText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";

type Band = QualityBands & { key: string; module: string; dimension: string; own: boolean };

const sum = (o: object) => (Object.values(o) as number[]).reduce((a, b) => a + b, 0);

export function Scoring({ bare }: { bare?: boolean } = {}) {
  const sc = useScoring();
  const qt = useQualityThresholds();
  const costFeatures = useCostFeatures();
  const cost = useCostModel();
  const fx = useFixture();
  const can = useCan();
  const edit = can("manage_settings");
  const { run, busy } = useAct();
  const [cfg, setCfg] = useState<ScoringConfig | null>(null);
  const [mod, setMod] = useState("*");
  const [dim, setDim] = useState("");
  const [bands, setBands] = useState<QualityBands>({ target: 90, warning: 75, critical: 60 });
  const [drop, setDrop] = useState<Band | null>(null);

  useSync(sc.data, (d) => { const { defaults: _d, ...c } = d; void _d; setCfg(c); });

  const dims = qt.data?.dimensions ?? [];
  const rows: Band[] = qt.data
    ? [
        ...dims.map((d) => ({ ...(qt.data.tenant[d] ?? qt.data.fallback), key: `*/${d}`, module: "*", dimension: d, own: true })),
        ...Object.entries(qt.data.modules).flatMap(([m, ds]) => Object.entries(ds).map(([d, b]) => ({ ...b, key: `${m}/${d}`, module: m, dimension: d, own: true }))),
      ]
    : [];

  useSectionChat("scoring", t("Scoring"), cfg ? [
    t("Scores are held to a target of {target}, a warning at {warning} and critical at {critical}.", { ...cfg.thresholds }),
    t("The dimension weights add up to {n}.", { n: fixed(sum(cfg.dimension_weights), 2) }),
    t("{n} quality bands are set.", { n: rows.length }),
  ] : [], [t("What score counts as on target?"), t("Which dimension weighs most?")]);

  const setW = (group: "dimension_weights" | "severity_weights" | "severity_multipliers" | "critical_tolerance", k: string, v: number) =>
    setCfg((c) => (c ? { ...c, [group]: { ...c[group], [k]: v } } : c));
  const setT = (k: keyof ScoringConfig["thresholds"], v: number) => setCfg((c) => (c ? { ...c, thresholds: { ...c.thresholds, [k]: v } } : c));

  const cols: Column<Band>[] = [
    { key: "module", label: t("Module"), sort: (r) => r.module, render: (r) => (r.module === "*" ? t("Tenant default") : <Code code={r.module} description={moduleText(r.module)} />) },
    { key: "dimension", label: t("Dimension"), sort: (r) => r.dimension, render: (r) => <Code code={r.dimension} description={labelText(r.dimension)} /> },
    { key: "target", label: t("Target"), align: "end", sort: (r) => r.target, render: (r) => r.target },
    { key: "warning", label: t("Warning"), align: "end", sort: (r) => r.warning, render: (r) => r.warning },
    { key: "critical", label: t("Critical"), align: "end", sort: (r) => r.critical, render: (r) => r.critical },
    { key: "act", label: t("Action"), render: (r) => edit ? (
      <span className="mx-links">
        <Button variant="ghost" onClick={() => { setMod(r.module); setDim(r.dimension); setBands({ target: r.target, warning: r.warning, critical: r.critical }); }}>{t("Edit")}</Button>
        {r.module !== "*" && <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Remove"), danger: true, disabled: busy, title: busy ? t("Wait for the last action to finish.") : undefined, onClick: () => setDrop(r) }]} />}
      </span>
    ) : null },
  ];

  const modules = ["*", ...Object.keys(qt.data?.modules ?? {})];
  const heaviest = cfg ? Object.entries(cfg.dimension_weights).sort((a, b) => b[1] - a[1])[0] : undefined;
  const brief = cfg
    ? t("Scores are on target from {target}, a warning from {warning} and critical below {critical}. {dimension} weighs most.", { ...cfg.thresholds, dimension: heaviest ? labelText(heaviest[0]) : "" })
    : t("How the quality score is weighted, and the bands each dimension is judged by.");
  const rulerLabels = { atRisk: t("At risk"), go: t("Go"), cap70: t("Cap at 70"), cap85: t("Cap at 85"), measured: (n: number) => t("Measured {n}", { n }) };
  const featureRows = costFeatures.data ?? [];
  const featureValues = cost.data?.features ?? {};
  return (
    <Frame slug="scoring" bare={bare} title={t("Scoring")} lead={brief} loading={sc.isLoading || qt.isLoading} error={sc.isError || qt.isError}>
      <Confirm open={drop !== null} danger title={t("Remove the {dimension} override for {module}", { dimension: labelText(drop?.dimension ?? ""), module: drop ? `${drop.module}, ${moduleText(drop.module)}` : "" })}
        confirmLabel={t("Remove the override")} cancelLabel={t("Cancel")}
        onConfirm={() => { const d = drop; setDrop(null); if (d) void run(() => deleteQualityThreshold(d.module, d.dimension), t("Override removed."), ["settings"]); }} onCancel={() => setDrop(null)}>
        {t("This object goes back to the tenant default bands for this dimension.")}
      </Confirm>
      {!cfg ? <EmptyState heading={t("No scoring configuration is available")} body={t("Reload the page. If this stays empty, ask an administrator to check the tenant.")} /> : (
        <>
          <Card title={t("Where the thresholds sit")} sub={t("Your target, warning and critical scores against the fixed gates at 70 and 85. Changes show here before you save.")}>
            <ScoreRuler ariaLabel={t("Score thresholds against the 70 and 85 gates")} labels={rulerLabels}
              marks={[
                { id: "critical", label: t("Critical score"), shown: cfg.thresholds.critical },
                { id: "warning", label: t("Warning score"), shown: cfg.thresholds.warning },
                { id: "target", label: t("Target score"), shown: cfg.thresholds.target },
              ]} />
          </Card>
          <Card title={t("Dimension weights")} sub={t("Weights add up to {n}. The score divides by the sum.", { n: fixed(sum(cfg.dimension_weights), 2) })}>
            <form className="mx-col" onSubmit={(e) => { e.preventDefault(); void run(() => putScoring(cfg), t("Scoring saved."), ["settings"]); }}>
              <table className="ab-weights">
                <thead><tr><th>{t("Dimension")}</th><th>{t("Weight")}</th><th>{t("Share")}</th></tr></thead>
                <tbody>
                  {Object.keys(cfg.dimension_weights).map((d) => {
                    const w = cfg.dimension_weights[d as keyof typeof cfg.dimension_weights];
                    return (
                      <tr key={d}>
                        <td><Code code={d} description={labelText(d)} /></td>
                        <td className="ab-pct"><span className="ab-pct-in">
                          <Input type="number" aria-label={t("Weight of {dimension} in percent", { dimension: labelText(d) })} step={1} min={0} max={100} value={Math.round(w * 1000) / 10} onChange={(e) => setW("dimension_weights", d, Number(e.target.value) / 100)} />%
                        </span></td>
                        <td><span className="mx-bar" role="img" aria-label={`${fixed(w * 100, 1)}%`}><span style={{ inlineSize: `${Math.min(100, w * 100)}%` }} /></span></td>
                      </tr>
                    );
                  })}
                </tbody>
                <tfoot data-tone={Math.abs(sum(cfg.dimension_weights) - 1) < 0.0005 ? "go" : "stop"}>
                  <tr><td>{t("Total")}</td><td className="mx-num">{fixed(sum(cfg.dimension_weights) * 100, 1)}%</td><td>{Math.abs(sum(cfg.dimension_weights) - 1) < 0.0005 ? "" : t("The weights do not add up to 100. The score divides by the sum.")}</td></tr>
                </tfoot>
              </table>
              <Num label={t("Target score")} value={cfg.thresholds.target} max={100} onChange={(v) => setT("target", v)} />
              <Num label={t("Warning score")} value={cfg.thresholds.warning} max={100} onChange={(v) => setT("warning", v)} />
              <Num label={t("Critical score")} value={cfg.thresholds.critical} max={100} onChange={(v) => setT("critical", v)} />
              {Object.keys(cfg.severity_weights).map((s) => (
                <Num key={`w${s}`} label={t("Weight of {severity} findings", { severity: labelText(s).toLowerCase() })} value={cfg.severity_weights[s]} step={0.5} onChange={(v) => setW("severity_weights", s, v)} />
              ))}
              {Object.keys(cfg.severity_multipliers).map((s) => (
                <Num key={`m${s}`} label={t("Penalty multiplier for {severity} findings", { severity: labelText(s).toLowerCase() })} value={cfg.severity_multipliers[s]} step={0.5} onChange={(v) => setW("severity_multipliers", s, v)} />
              ))}
              {Object.keys(cfg.critical_tolerance).map((k) => (
                <Num key={`c${k}`} label={k === "pct" ? t("Critical tolerance as a share of rows") : t("Critical tolerance in rows")} value={cfg.critical_tolerance[k]} step={k === "pct" ? 0.05 : 1} onChange={(v) => setW("critical_tolerance", k, v)} />
              ))}
              {edit && (
                <div className="mx-links">
                  <Button variant="primary" type="submit" disabled={busy} title={busy ? t("Working…") : t("Save these settings")}>{t("Save")}</Button>
                  <Button variant="secondary" type="button" onClick={() => { const { defaults, ...c } = sc.data!; setCfg(c as ScoringConfig); void defaults; }}>{t("Use the defaults")}</Button>
                </div>
              )}
            </form>
          </Card>
          <Card title={t("Quality bands")} sub={t("Target, warning and critical per dimension. A module row overrides the tenant default.")}>
            <DataTable<Band> label={t("Quality bands")} columns={cols} rows={rows} rowKey={(r) => r.key} height={320} />
            {edit && (
              <form className="mx-col" onSubmit={(e) => { e.preventDefault(); if (dim) void run(() => putQualityThreshold({ module: mod, dimension: dim, ...bands }), t("Bands saved."), ["settings"]); }}>
                <Field label={t("Module")} hint={t("Use * for the tenant default.")}>
                  <Input list="mx-band-modules" value={mod} onChange={(e) => setMod(e.target.value.trim() || "*")} />
                </Field>
                <datalist id="mx-band-modules">{modules.map((m) => <option key={m} value={m} />)}</datalist>
                <Field label={t("Dimension")}>
                  <Select value={dim} onChange={(e) => setDim(e.target.value)} options={[{ value: "", label: t("Choose a dimension") }, ...dims.map((d) => ({ value: d, label: labelText(d) }))]} />
                </Field>
                <Num label={t("Target")} value={bands.target} max={100} onChange={(v) => setBands({ ...bands, target: v })} />
                <Num label={t("Warning")} value={bands.warning} max={100} onChange={(v) => setBands({ ...bands, warning: v })} />
                <Num label={t("Critical")} value={bands.critical} max={100} onChange={(v) => setBands({ ...bands, critical: v })} />
                <div className="mx-links"><Button variant="primary" type="submit" disabled={busy || !dim} title={busy ? t("Working…") : !dim ? t("Choose a dimension first.") : t("Save these bands")}>{t("Save bands")}</Button></div>
              </form>
            )}
          </Card>
          <Card title={t("Gates by country")} sub={t("Every country is held to the gates at 70 and 85.")}>
            <EmptyState heading={t("Per-country gates cannot be set yet")} body={t("The API stores bands by object and dimension, not by country. Per-country gates need a storage endpoint that does not exist yet.")} />
          </Card>
          <Card title={t("Cost model features")} sub={t("The value of one blocked record for each feature a config rule can block. Change the values in Settings.")}>
            {featureRows.length === 0 ? <EmptyState heading={t("No cost model features")} body={t("Features appear once config impact rules exist for a connected system.")} /> : (
              <DataTable<{ feature: string; l1: string | null }> label={t("Cost model features")} rows={featureRows} rowKey={(r) => r.feature} height={240}
                columns={[
                  { key: "feature", label: t("Feature"), sort: (r) => r.feature, render: (r) => <Code code={r.feature} description={r.l1 ?? ""} /> },
                  { key: "value", label: t("Value per blocked record"), align: "end", sort: (r) => featureValues[r.feature] ?? 0, render: (r) => (r.feature in featureValues ? `${featureValues[r.feature]} ${cost.data?.currency ?? ""}` : t("Not set")) },
                ]} />
            )}
            <div className="mx-links"><Link href={withFixture("/admin/settings", fx)}>{t("Open settings")}</Link></div>
          </Card>
        </>
      )}
    </Frame>
  );
}
