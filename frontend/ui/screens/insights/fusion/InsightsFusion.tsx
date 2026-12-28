"use client";

/**
 * Design D insights: findings by effect, the Aletheia panel, cause clusters, value at risk and the SAP settings behind the findings.
 * Every figure is read from /insights/findings, /insights/root-causes, /insights/proven-cost and the config impact of the latest run.
 * The Aletheia panel is deterministic: it states the top finding from those same figures.
 */
import { useState } from "react";
import Link from "next/link";
import { getConfigImpact } from "@/lib/api/v2/object";
import { getCauseClusters, getFindings, getOverview, getProvenCost, type AletheiaFinding } from "@/lib/api/v2/insights";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Button, EmptyState, FieldChip, Input, Skeleton, useAletheia, useAletheiaScope } from "@/ui/kit";
import { useHref } from "../../load/common";
import { fieldText } from "../../work/shared";
import { Mod, modText, money, n0, useQ } from "../shared";
import { FusionHead, FusionPage, FxCard, FxExport } from "./FusionShell";

/** Where the next-step button of a finding leads, and what it says. */
export function nextStep(f: AletheiaFinding): { to: string; label: string; tip: string } {
  const rule = `/r/${encodeURIComponent(f.check_id)}`;
  switch (f.action.kind) {
    case "cleanse": return { to: `/work?module=${encodeURIComponent(f.module)}&rule=${encodeURIComponent(f.check_id)}`, label: t("Fix in bulk"), tip: t("Open the records this rule flags and fix them together") };
    case "tune": return { to: `${rule}?tab=fix`, label: t("Tune rule"), tip: t("Open the rule and review its tuned version") };
    case "merge":
    case "across": return { to: "/mdm/match", label: t("Open match"), tip: t("Open match and merge for the duplicate pairs") };
    case "assign": return { to: rule, label: t("Send to steward"), tip: t("Open the rule and set who owns it") };
    default: return { to: rule, label: t("Open rule"), tip: t("Open the rule and its evidence") };
  }
}

/** Share of the open records that the biggest `n` causes explain, as a whole percent. Null without records. */
export function topShare(records: number[], n = 5): { n: number; pct: number } | null {
  const total = records.reduce((s, r) => s + r, 0);
  if (total <= 0) return null;
  const top = [...records].sort((a, b) => b - a).slice(0, n);
  return { n: top.length, pct: Math.round((top.reduce((s, r) => s + r, 0) / total) * 100) };
}

function Spark({ values }: { values: (number | null)[] }) {
  const vs = values.slice(-5);
  const max = Math.max(1, ...vs.map((v) => v ?? 0));
  if (vs.every((v) => v === null)) return <span className="fx-note">{t("n/a")}</span>;
  return <span className="fx-spark" aria-hidden>{vs.map((v, i) => <i key={i} style={{ height: `${Math.max(8, Math.round(((v ?? 0) / max) * 100))}%` }} />)}</span>;
}

function Delta({ n }: { n: number | null }) {
  if (n === null) return <small className="fx-note">{t("n/a")}</small>;
  if (n === 0) return <small className="fx-delta" data-tone="bad">{t("No change")}</small>;
  return <small className="fx-delta" data-tone={n < 0 ? "good" : "bad"}>{t("{n} since the previous run", { n: `${n < 0 ? "-" : "+"}${n0(Math.abs(n))}` })}</small>;
}

export function InsightsFusion() {
  useInterfaceLang();
  const href = useHref();
  const text = useRuleText();
  const al = useAletheia();
  const [ask, setAsk] = useState("");
  const found = useQ("fx-found", () => getFindings());
  const clusters = useQ("fx-clusters", getCauseClusters);
  const cost = useQ("fx-cost", getProvenCost);
  const ov = useQ("overview", getOverview);
  const run = ov.data?.version_id ?? null;
  const impact = useQ("config-impact", () => getConfigImpact(run ?? ""), [run], run != null);

  const findings = [...(found.data?.findings ?? [])].sort((a, b) => b.impact - a.impact);
  const cl = clusters.data?.clusters ?? [];
  const share = topShare(cl.map((c) => c.records));
  const top = findings[0];
  const cur = found.data?.currency ?? cost.data?.currency ?? "";
  const loading = found.isLoading;
  const title = share
    ? t("{n} causes explain {pct}% of the open work. Fix the cause and the rows clear together.", { n: n0(share.n), pct: n0(share.pct) })
    : t("Nothing is open. Aletheia found no failing records in the latest run.");
  const ruleName = (f: AletheiaFinding) => text(f.check_id) || f.name;
  const topBlocks = top?.money.features[0]?.feature;

  useAletheiaScope({
    key: "insights/findings", label: t("Scoped to all your objects"), suggestions: [t("Which finding should I fix first?")],
    answer: () => (top ? { text: t("{rule} has the largest effect: {n} records fail.", { rule: `${top.check_id} ${ruleName(top)}`, n: n0(top.affected) }) } : { text: t("Nothing is open in the latest run.") }),
  });

  return (
    <FusionPage>
      <FusionHead eyebrow={t("Insights, what Aletheia found across all objects")} title={title}
        lead={t("Each finding names the rule, the field, how many records, what it blocks in the business and what to do next. Values are estimates from the cost model, shown with their basis.")} />
      {loading ? <Skeleton lines={8} label={t("Loading {screen}", { screen: t("Insights") })} /> : (
        <>
          <div className="fx-row" data-cols="2w">
            <FxCard title={t("Findings, largest effect first")} action={<span className="fx-actions"><FxExport id="findings" title={t("Findings, largest effect first")}
              columns={[{ key: "rule", header: t("Finding") }, { key: "field", header: t("Field") }, { key: "module", header: t("Object") }, { key: "records", header: t("Records") }, { key: "blocks", header: t("Blocks") }, { key: "risk", header: t("Value at risk") }]}
              rows={findings.map((f) => ({ rule: `${f.check_id} ${ruleName(f)}`, field: f.field ? `${f.field} ${fieldText(f.field)}` : "", module: modText(f.module), records: f.affected, blocks: f.money.features[0]?.feature ?? "", risk: f.money.cost_at_risk != null ? money(f.money.cost_at_risk, f.money.currency || cur) : "" }))} />
              <Button href={href("/reports")} title={t("Open the report library to export these findings")}>{t("Export")}</Button></span>}>
              {findings.length === 0 ? <EmptyState heading={t("No findings")} body={t("The latest run has no failing rule.")} /> : (
                <table className="fx-tbl">
                  <thead><tr><th>{t("Finding")}</th><th className="fx-end">{t("Records")}</th><th>{t("Last 5 runs")}</th><th>{t("Blocks")}</th><th>{t("Next step")}</th></tr></thead>
                  <tbody>
                    {findings.slice(0, 8).map((f) => {
                      const step = nextStep(f);
                      const feat = f.money.features[0];
                      return (
                        <tr key={f.id}>
                          <td>
                            <strong>{ruleName(f)}</strong>
                            <small className="fx-code"><FieldChip code={f.check_id} description={ruleName(f)} />{f.field ? <> <FieldChip code={f.field} description={fieldText(f.field)} /></> : null}</small>
                            <small>{modText(f.module)}</small>
                          </td>
                          <td className="fx-end"><strong>{n0(f.affected)}</strong><Delta n={f.delta_affected} /></td>
                          <td><Spark values={f.spark} /></td>
                          <td>{feat ? <>{feat.feature}<small>{f.money.cost_at_risk != null ? t("About {v} a year at risk", { v: money(f.money.cost_at_risk, f.money.currency || cur) }) : t("n/a")}</small></> : <small>{t("n/a")}</small>}</td>
                          <td><Button href={href(step.to)} title={step.tip}>{step.label}</Button></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </FxCard>
            <FxCard title={t("Aletheia")} sub={t("Scoped to all your objects")}>
              {top ? (
                <div className="fx-chat">
                  <p className="fx-q">{t("Which finding should I fix first?")}</p>
                  <p>{t("{rule} has the largest effect: {n} records fail{blocks}.", { rule: `${top.check_id} ${ruleName(top)}`, n: n0(top.affected), blocks: topBlocks ? t(", which blocks {f}", { f: topBlocks }) : "" })}</p>
                  {top.auto_fix_pct != null ? (
                    <ul className="fx-bars"><li><span>{t("Fixable automatically")}</span><span className="fx-track"><i className="fx-fill" style={{ width: `${Math.round(top.auto_fix_pct)}%` }} /></span><span className="fx-val">{Math.round(top.auto_fix_pct)}%</span></li></ul>
                  ) : null}
                  <p className="fx-note">{t("Evidence")}</p>
                  <div className="fx-pills"><FieldChip code={top.check_id} description={ruleName(top)} /><Mod code={top.module} /></div>
                  <Button className="fx-act" href={href(nextStep(top).to)} title={nextStep(top).tip}>{nextStep(top).label}</Button>
                  <Button className="fx-act" href={href(`/r/${encodeURIComponent(top.check_id)}`)} title={t("Open the rule and its evidence")}>{t("Open {rule}", { rule: top.check_id })}</Button>
                </div>
              ) : <EmptyState heading={t("Nothing to ask about")} body={t("Aletheia has no open finding.")} />}
              <form className="fx-ask" onSubmit={(e) => { e.preventDefault(); if (ask.trim()) { al.ask(ask.trim()); al.setOpen(true); setAsk(""); } }}>
                <Input aria-label={t("Ask about all your objects")} placeholder={t("Ask about all your objects")} value={ask} onChange={(e) => setAsk(e.target.value)} />
                <Button variant="primary" type="submit" title={t("Ask Aletheia")} disabled={!ask.trim()}>{t("Ask")}</Button>
              </form>
            </FxCard>
          </div>
          <div className="fx-row" data-cols="3c">
            <FxCard title={t("Cause clusters")} sub={t("The fields that carry the most failing records")} action={<FxExport id="cause-clusters" title={t("Cause clusters")}
              columns={[{ key: "field", header: t("Field") }, { key: "module", header: t("Object") }, { key: "records", header: t("Records") }, { key: "rules", header: t("Rules") }]}
              rows={[...cl].sort((a, b) => b.records - a.records).map((c) => ({ field: c.field ? `${c.field} ${fieldText(c.field)}` : t("Not tied to one field"), module: modText(c.module), records: c.records, rules: c.rules.join(", ") }))} />}>
              {cl.length === 0 ? <EmptyState heading={t("No causes")} body={t("No failing records to group.")} /> : (
                <ul className="fx-bars">
                  {[...cl].sort((a, b) => b.records - a.records).slice(0, 6).map((c) => {
                    const max = Math.max(1, ...cl.map((x) => x.records));
                    return (
                      <li key={c.key}>
                        <span>{c.field ? <FieldChip code={c.field} description={fieldText(c.field)} /> : t("Not tied to one field")}<small className="fx-note"><Link href={href(`/work?module=${encodeURIComponent(c.module)}${c.rules.length === 1 ? `&rule=${encodeURIComponent(c.rules[0])}` : ""}`)} title={t("Open the records of this object that fail")}>{modText(c.module)}</Link></small></span>
                        <span className="fx-track"><i className="fx-fill" style={{ width: `${Math.round((c.records / max) * 100)}%` }} /></span>
                        <span className="fx-val">{n0(c.records)}<small className="fx-note">{t("{n} rules", { n: n0(c.rules.length) })}</small></span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </FxCard>
            <FxCard title={t("Value at risk by business area")} sub={t("Estimated from the cost model")} action={<FxExport id="value-at-risk" title={t("Value at risk by business area")}
              columns={[{ key: "area", header: t("Business area") }, { key: "value", header: t("Value at risk") }]}
              rows={(cost.data?.value_at_risk_by_l1 ?? []).map((r) => ({ area: r.l1, value: money(r.value_at_risk, cost.data?.currency) }))} />}>
              {(cost.data?.value_at_risk_by_l1 ?? []).length === 0 ? <EmptyState heading={t("No value at risk")} body={t("The cost model has no estimate for the latest run.")} /> : (
                <ul className="fx-bars">
                  {[...(cost.data?.value_at_risk_by_l1 ?? [])].sort((a, b) => b.value_at_risk - a.value_at_risk).map((r) => {
                    const max = Math.max(1, ...(cost.data?.value_at_risk_by_l1 ?? []).map((x) => x.value_at_risk));
                    return <li key={r.l1}><span>{r.l1}</span><span className="fx-track"><i className="fx-fill" style={{ width: `${Math.round((r.value_at_risk / max) * 100)}%` }} /></span><span className="fx-val">{money(r.value_at_risk, cost.data?.currency)}</span></li>;
                  })}
                </ul>
              )}
              <p className="fx-note">{t("Basis: the proven cost of each failing rule from the cost model.")} <Button variant="ghost" href={href("/insights/value")} title={t("Open the cost model and its basis")}>{t("See the cost model")}</Button></p>
            </FxCard>
            <FxCard title={t("SAP settings behind the findings")} sub={t("What each failing rule blocks in the target system")} action={<FxExport id="sap-settings" title={t("SAP settings behind the findings")}
              columns={[{ key: "setting", header: t("Setting") }, { key: "system", header: t("System") }, { key: "effect", header: t("Effect") }, { key: "rules", header: t("Behind finding") }]}
              rows={(impact.data ?? []).map((r) => ({ setting: r.feature, system: r.system, effect: r.status, rules: r.blocking_findings.map((b) => b.check_id).join(", ") }))} />}>
              {(impact.data ?? []).length === 0 ? <EmptyState heading={t("No feature impact mapped")} body={t("Impact shows which features a failing rule blocks.")} /> : (
                <table className="fx-tbl">
                  <thead><tr><th>{t("Setting")}</th><th>{t("Effect")}</th></tr></thead>
                  <tbody>
                    {(impact.data ?? []).slice(0, 6).map((r) => (
                      <tr key={`${r.system}/${r.feature}`}>
                        <td><strong>{r.feature}</strong><small>{r.system}</small></td>
                        <td><span className="fx-tag">{r.status === "blocked" ? t("Blocked") : r.status === "degraded" ? t("Degraded") : t("Lets it in")}</span>
                          {r.blocking_findings.length ? <small>{t("Behind finding")} {r.blocking_findings.map((b) => <FieldChip key={b.check_id} code={b.check_id} description={text(b.check_id)} wrap />)}</small> : null}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </FxCard>
          </div>
          <p className="fx-note">{t("Figures are read from the latest run and the cost model. Direction D by NXT Meridian.")}</p>
        </>
      )}
    </FusionPage>
  );
}
