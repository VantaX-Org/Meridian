"use client";

import "./rules.css";
import { useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { formatModuleName } from "@/lib/format";
import { exportRulesBulk, importRulesBulk } from "@/lib/api/v2/roles";
import { exportRules } from "@/lib/api/v2/setup-d";
import type { Rule } from "@/lib/api/rules";
import { bytesToBase64 } from "@/lib/api/download";
import { Button, Chip, DataTable, EmptyState, ErrorState, FieldChip, ImportDialog, Search, Select, SeverityPill, Skeleton, StatTile, useAletheia, useAletheiaScope, useSheet, type Column, ActionMenu, TabPanel, Tabs } from "@/ui/kit";
import { SetupTabs } from "@/ui/kit";
import { PageHeader } from "@/ui/kit";
import { GovernStrip } from "@/ui/screens/govern/Strip";
import { useCrumbs } from "@/ui/screens/flow";
import { RulesHero } from "./RulesHero";
import type { Severity } from "@/ui/kit/SeverityStrip";
import { compactCount, pct, ruleCheck, SEVERITIES, sevLabel } from "./format";
import { useRuleLibrary, useRulesSummary } from "./queries";
import { Precision } from "./Precision";
import { AdvisoryChip, useAdvisorySet } from "./Advisory";
import { CoverageView, DraftsView, FixDraftsView, LearnedView, PacksView } from "./RulesViews";

const VIEWS = ["library", "drafts", "learned", "coverage", "packs", "fix-drafts", "precision"] as const;
type View = (typeof VIEWS)[number];
const viewLabel = (v: View) => (v === "library" ? t("Library") : v === "drafts" ? t("Drafts") : v === "learned" ? t("Learned") : v === "coverage" ? t("Coverage") : v === "packs" ? t("Policy packs") : v === "fix-drafts" ? t("Fix drafts") : t("Precision"));

/** The rule library and everything around it: authoring, learned rules, coverage, packs, fix drafts. Journey J5 step one. */
export function Rules() {
  useInterfaceLang();
  const fx = useFixture();
  const chat = useAletheia();
  const sheet = useSheet();
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const raw = params.get("view");
  const view: View = (VIEWS as readonly string[]).includes(raw ?? "") ? (raw as View) : "library";
  const crumbs = useCrumbs();
  const advisory = useAdvisorySet();
  const lib = useRuleLibrary();
  const sum = useRulesSummary().data?.summary;
  const rules = lib.data?.rules ?? [];
  const modules = [...new Set(rules.map((r) => r.module))].sort();
  const href = (p: string) => withFixture(p, fx);
  const [q, setQ] = useState("");
  const [sev, setSev] = useState<string | null>(null);
  const [module, setModule] = useState("");
  const [importing, setImporting] = useState(false);

  const go = (v: View) => { const p = new URLSearchParams(params.toString()); if (v === "library") p.delete("view"); else p.set("view", v); const s = p.toString(); router.replace(s ? `${path}?${s}` : path); };

  useAletheiaScope({
    key: "rules",
    label: t("Asking about the rule library"),
    suggestions: [t("Which rules fail the most records?"), t("Which objects have the fewest rules?")],
    answer: (prompt) => {
      const worst = [...rules].filter((r) => r.last_affected_count).sort((a, b) => (b.last_affected_count ?? 0) - (a.last_affected_count ?? 0)).slice(0, 3);
      if (prompt === t("Which objects have the fewest rules?")) {
        const by = modules.map((m) => ({ m, n: rules.filter((r) => r.module === m).length })).sort((a, b) => a.n - b.n).slice(0, 3);
        return { text: by.map((x) => t("{module} has {n} rules", { module: formatModuleName(x.m), n: x.n })).join(". "), evidence: by.map((x) => formatModuleName(x.m)), actions: [{ id: "cov", label: t("Open coverage"), onClick: () => { go("coverage"); chat.setOpen(false); } }] };
      }
      return { text: worst.map((r) => `${ruleCheck(r)}: ${compactCount(r.last_affected_count ?? 0)}`).join(", ") || t("No rule has run yet."), evidence: worst.map((r) => r.name), actions: [{ id: "lib", label: t("Open the library"), onClick: () => { go("library"); chat.setOpen(false); } }] };
    },
  });

  const shown = rules.filter((r) => (!q || `${ruleCheck(r)} ${r.name} ${r.description}`.toLowerCase().includes(q.toLowerCase())) && (!sev || r.severity === sev) && (!module || r.module === module));
  const cols: Column<Rule>[] = [
    { key: "rule", label: t("Rule"), render: (r) => <span className="mx-chips"><FieldChip code={ruleCheck(r)} description={r.name.slice(ruleCheck(r).length).replace(/^\s*:\s*/, "")} />{advisory.has(ruleCheck(r)) ? <AdvisoryChip /> : null}</span>, sort: (r) => ruleCheck(r) },
    { key: "mod", label: t("Object"), render: (r) => formatModuleName(r.module), sort: (r) => r.module },
    { key: "sev", label: t("Severity"), render: (r) => <SeverityPill sev={r.severity as Severity} label={sevLabel(r.severity)} />, sort: (r) => SEVERITIES.indexOf(r.severity as (typeof SEVERITIES)[number]) },
    { key: "on", label: t("State"), render: (r) => (r.enabled ? t("On") : t("Off")), sort: (r) => Number(r.enabled) },
    { key: "pass", label: t("Pass rate"), render: (r) => pct(r.last_pass_rate), sort: (r) => r.last_pass_rate ?? -1, align: "end" },
    { key: "fail", label: t("Records failing"), render: (r) => (r.last_affected_count == null ? t("n/a") : compactCount(r.last_affected_count)), sort: (r) => r.last_affected_count ?? -1, align: "end" },
  ];

  const read = async (f: File) => {
    const format = f.name.toLowerCase().endsWith(".xlsx") ? "xlsx" as const : "yaml" as const;
    return { format, content: format === "xlsx" ? bytesToBase64(new Uint8Array(await f.arrayBuffer())) : await f.text() };
  };

  const enabled = rules.filter((r) => r.enabled).length;
  const own = (sum ?? []).filter((x) => x.source !== "yaml").reduce((n, x) => n + x.count, 0);
  const worstRule = [...rules].filter((r) => r.last_affected_count).sort((a, b) => (b.last_affected_count ?? 0) - (a.last_affected_count ?? 0))[0];
  const failing = rules.reduce((n, r) => n + (r.last_affected_count ?? 0), 0);

  return (
    <div className="mx-col">
      <SetupTabs at="rules" />
      <PageHeader variant="stage" crumbs={crumbs("rules")}
        title={lib.data ? t("{n} rules across {m} objects, {on} switched on, {own} written by your team or mined from your data.", { n: compactCount(rules.length), m: compactCount(modules.length), on: compactCount(enabled), own: compactCount(own) }) : t("Every check Meridian runs.")}
        lead={t("Every check Meridian runs, and the tools to write, tune and switch them on.")}
        visual={<RulesHero />}
        actions={
          <>
            <Button variant="primary" href={href("/rules/dry-run")} title={t("Draft a new rule and try it on real records before it goes live")}>{t("Write a rule")}</Button>
            <Button variant="secondary" href={href("/rules/promotion")} title={t("See rules moving from draft to live and who approved each step")}>{t("Rule promotion")}</Button>
            <ActionMenu label={t("More")} items={[
              { id: "scoring", label: t("Scoring weights and thresholds"), onClick: () => router.push(href("/admin/scoring")) },
              { id: "yaml", label: `${t("Export rules")}: ${t("YAML")}`, onClick: () => void exportRulesBulk("yaml") },
              { id: "xlsx", label: `${t("Export rules")}: ${t("Excel workbook")}`, onClick: () => void exportRulesBulk("xlsx") },
              { id: "csv", label: t("Rule list as CSV, with the filters shown"), onClick: () => void exportRules("csv", { module: module || undefined, severity: sev ?? undefined, search: q || undefined }) },
              { id: "list-xlsx", label: t("Rule list as Excel, with the filters shown"), onClick: () => void exportRules("xlsx", { module: module || undefined, severity: sev ?? undefined, search: q || undefined }) },
              { id: "import", label: t("Import rules"), onClick: () => setImporting(true) },
            ]} />
          </>
        }
      />
      <GovernStrip line={rules.length ? (worstRule ? t("{rule} fails the most records: {n}.", { rule: ruleCheck(worstRule), n: compactCount(worstRule.last_affected_count ?? 0) }) : t("No rule has run yet.")) : null}
        empty={t("Aletheia reads the library once rules exist.")}
        actions={[{ id: "cov", label: t("Open coverage"), title: t("Show rules by object and dimension"), onClick: () => go("coverage") }]} />
      <ImportDialog open={importing} onClose={() => setImporting(false)} label={t("Import rules")} closeLabel={t("Close")}
        accept=".yaml,.yml,.xlsx" fileLabel={t("Rule file to import")} hint={t("Drop a YAML file or an Excel workbook of rules.")} target={t("Rule library")}
        validate={async (f) => {
          const { format, content } = await read(f);
          const r = await importRulesBulk(format, content, true);
          return { ready: r.valid, warnings: 0, rejected: r.total - r.valid, problems: r.rows.filter((x) => !x.ok).map((x) => ({ row: String(x.row), column: t("Rule"), problem: x.errors.join(", ") })) };
        }}
        apply={async (f) => {
          const { format, content } = await read(f);
          const r = await importRulesBulk(format, content, false);
          await lib.refetch();
          return t("Rules imported") + ": " + r.valid;
        }} />

      <Tabs idBase="rules-view" label={t("Rule views")} value={view} onChange={(v) => go(v as View)} items={VIEWS.map((v) => ({ id: v, label: viewLabel(v) }))} />

      <TabPanel idBase="rules-view" value={view} className="mx-col">
      {view === "drafts" ? <DraftsView /> : null}
      {view === "learned" ? <LearnedView modules={modules} /> : null}
      {view === "coverage" ? <CoverageView modules={modules} /> : null}
      {view === "packs" ? <PacksView /> : null}
      {view === "precision" ? <Precision /> : null}
      {view === "fix-drafts" ? <FixDraftsView fixture={fx} /> : null}
      {view === "library" ? (
        lib.isLoading ? <Skeleton lines={6} label={t("Loading the rules")} />
        : lib.isError ? <ErrorState heading={t("The rules could not be loaded")} retryLabel={t("Try again")} onRetry={() => void lib.refetch()} />
        : (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Rules")} value={compactCount(rules.length)} note={t("In the rule library")} />
              <StatTile label={t("Switched on")} value={compactCount(enabled)} bar={rules.length ? (enabled / rules.length) * 100 : 0} barTone="pass" note={t("of {n} rules", { n: compactCount(rules.length) })} />
              <StatTile label={t("Objects covered")} value={compactCount(modules.length)} note={t("Objects with at least one rule")} />
              <StatTile label={t("Records failing")} value={compactCount(failing)} note={t("Summed over rules, latest run")} />
            </dl>
            <div className="mx-rules-row">
              <Search value={q} onChange={setQ} label={t("Search rules")} clearLabel={t("Clear search")} placeholder={t("Search by rule, field or text")} />
              <Select aria-label={t("Object")} value={module} onChange={(e) => setModule(e.target.value)} options={[{ value: "", label: t("All objects") }, ...modules.map((m) => ({ value: m, label: formatModuleName(m) }))]} />
              <Chip selected={sev === null} onClick={() => setSev(null)}>{t("All severities")}</Chip>
              {SEVERITIES.map((s) => <Chip key={s} selected={sev === s} onClick={() => setSev(sev === s ? null : s)} count={rules.filter((r) => r.severity === s).length}>{sevLabel(s)}</Chip>)}
            </div>
            {shown.length ? (
              <DataTable id="rules-1" viewMenu columns={cols} rows={shown} rowKey={(r) => r.id} label={t("Rule library")} height={520} selected={null} onSelect={(r) => sheet.open("library-rule", { id: r.id })} />
            ) : <EmptyState heading={t("No rule matches")} body={t("Clear the search or the severity to see every rule.")} />}
            <p className="mx-muted">{t("Pick a rule for its summary; open it for the fix, history and failing records.")}</p>
          </>
        )
      ) : null}
      </TabPanel>
    </div>
  );
}
