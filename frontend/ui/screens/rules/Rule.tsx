"use client";

import { Flow, RULE_STEPS, useCrumbs } from "@/ui/screens/flow";
import { useSearchParams } from "next/navigation";
import "./rules.css";
import { useState } from "react";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useRuleHistory, useRuleScope } from "@/lib/v2/object-queries";
import { labelText, moduleText } from "@/lib/v2/labels";
import { Button, DetailPanel, ErrorState, PageHeader, Skeleton, useAletheia, useAletheiaScope } from "@/ui/kit";
import { checkId, compactCount, pct, sevLabel } from "./format";
import { RuleFix } from "./RuleFix";
import { RuleBoard } from "./RuleBoard";
import { AdvisoryBanner } from "./RulePrecisionCard";
import { AdvisoryChip, useAdvisorySet } from "./Advisory";
import { HistoryTab, OverviewTab, WhyTab } from "./RuleTabs";
import { ProveTab } from "./RuleProve";
import { objectPath } from "@/ui/screens/object-tabs/TabFrame";

/** One rule: what it checks, why, who fails it, and every way to change it. Journey J5 step two and three. */
export function Rule({ id: raw }: { id: string }) {
  const crumbs = useCrumbs();
  useInterfaceLang();
  const id = checkId(decodeURIComponent(raw));
  const fx = useFixture();
  const chat = useAletheia();
  const [tab, setTab] = useState(useSearchParams().get("tab") ?? "overview");
  const scope = useRuleScope(id);
  const hist = useRuleHistory(id).data;
  const advisory = useAdvisorySet().has(id);
  const href = (p: string) => withFixture(p, fx);
  const s = scope.data;
  const cyclePath = `/work?${new URLSearchParams({ ...(s?.module ? { module: s.module } : {}), rule: id })}`;

  useAletheiaScope({
    key: `rule/${id}`,
    label: t("Asking about {rule}", { rule: id }),
    suggestions: [t("Why do these fail?"), t("Which fixes are safe?"), t("Is this rule too noisy?")],
    answer: (prompt) => {
      const why = prompt === t("Why do these fail?");
      const safe = prompt === t("Which fixes are safe?");
      const last = hist?.[0];
      return {
        text: safe
          ? t("{n} of {m} open records have a proposed fix. Review each against the value found before applying; none applies without your action.", { n: compactCount(s?.failing_records ?? 0), m: compactCount(last?.total_count ?? 0) })
          : why
          ? (s?.authority.why_it_matters ?? t("{rule} checks {message}", { rule: id, message: s?.definition.message ?? id }))
          : t("{rule} fails {n} records in its latest run, a pass rate of {p}.", { rule: id, n: compactCount(last?.affected_count ?? 0), p: pct(last?.pass_rate) }),
        evidence: s ? [s.definition.message ?? id, t("{n} records fail now", { n: compactCount(s.failing_records) })] : [],
        actions: [{ id: "fix", label: t("Open the fix tab"), onClick: () => { setTab("fix"); chat.setOpen(false); } }],
      };
    },
  });

  if (scope.isLoading) return <Skeleton lines={8} label={t("Loading the rule")} />;
  if (scope.isError || !s) return <ErrorState heading={t("The rule could not be loaded")} retryLabel={t("Try again")} onRetry={() => void scope.refetch()} />;

  return (
    <>
      <nav className="mx-crumb" aria-label={t("Breadcrumb")}>
        {s.module ? <><a href={href(objectPath(s.objects[0]?.system_id ?? "", s.module))}>{moduleText(s.module)}</a> / </> : null}
        <a href={href("/rules")}>{t("Rules")}</a>
        {s.definition.dimension ? <> / {labelText(s.definition.dimension)}</> : null}
      </nav>
      <PageHeader stepper={<Flow label={t("Rule change")} at={tab === "fix" ? 1 : 0} steps={RULE_STEPS()} />} crumbs={crumbs("rules",`${id} ${s.name ?? ""}`.trim())}
        title={`${id} ${s.name ?? ""}`.trim()}
        context={<><span className="mx-sev" data-sev={s.definition.severity}><i className="mx-dot" aria-hidden="true" />{sevLabel(s.definition.severity)}</span>{advisory ? <> <AdvisoryChip /></> : null}</>}
        actions={<>
          <Button variant="primary" href={href(cyclePath)}>{t("Open in clean cycle")}</Button>
          <Button variant="secondary" href={href(`/rules/dry-run?rule=${encodeURIComponent(id)}${s.module ? `&module=${encodeURIComponent(s.module)}` : ""}`)}>{t("Try a change")}</Button>
        </>}
      />
      {advisory ? <AdvisoryBanner checkId={id} /> : null}
      <RuleBoard id={id} scope={s} />
      <DetailPanel
        idBase="mx-rule-tabs"
        label={t("Rule")}
        tabsLabel={t("Rule detail")}
        header={<><span className="mx-sev" data-sev={s.definition.severity}><i className="mx-dot" aria-hidden="true" />{sevLabel(s.definition.severity)}</span> <h2 className="mx-card-t">{s.name ?? id}</h2></>}
        tabs={[{ id: "overview", label: t("Overview") }, { id: "fix", label: t("Fix") }, { id: "why", label: t("Why") }, { id: "history", label: t("History") }, { id: "prove", label: t("Prove in SAP") }]}
        value={tab}
        onChange={setTab}
      >
        {tab === "overview" ? <OverviewTab id={id} scope={s} /> : null}
        {tab === "fix" ? <RuleFix id={id} scope={s} /> : null}
        {tab === "why" ? <WhyTab id={id} scope={s} /> : null}
        {tab === "history" ? <HistoryTab id={id} /> : null}
        {tab === "prove" ? <ProveTab id={id} scope={s} /> : null}
      </DetailPanel>
    </>
  );
}
