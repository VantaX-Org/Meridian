import type { SheetDef } from "./kit/SheetHost";
import { t } from "@/lib/v2/i18n";
import { renderBalance, renderDelegations, renderInvite, renderPerson } from "./screens/people/sheets";
import { renderTeamAccess } from "./screens/people/TeamAccess";
import { createElement } from "react";
import { GoldenSheet } from "./screens/mdm/GoldenSheet";
import { TermSheet } from "./screens/mdm/catalogue/TermSheet";
import { ADMIN_SHEETS } from "./screens/admin/sheets";
import { RUN_SHEETS } from "./screens/runs/sheets";
import { LibraryRuleSheet, PolicySheet, RuleSheet } from "./screens/rules/RuleSheet";
import { OpenDocumentsSheet, workSheets } from "./screens/work/sheets";
import { DormantSheet } from "./screens/work/Dormant";
import { TermWordSheet } from "./screens/mdm/catalogue/Wording";
import { TemplateSheet } from "./screens/mdm/catalogue/TemplateSheet";
import { GateReviewSheet } from "./screens/rules/GateReview";
import { AttributeReviewSheet } from "./screens/object-tabs/AttributeReview";
import { LayerEntrySheet } from "./screens/rules/RuleW5Cards";
import { RebuildSheet, type RebuildArg } from "./screens/admin/RebuildSheet";
import { OverrideSheet, RuleSheet2, ScenarioSheet } from "./screens/load/KeySheets";
import { PRODUCTION_WRITES_SHEET, ProductionWritesSheet } from "./screens/systems/ProductionWrites";

/** The sheets any screen can open with useSheet().open(id, arg). Add one entry per sheet; keep its body in the screen's own folder. */
export const SHEETS: Record<string, SheetDef> = {
  // live-write gate: open or close a production system to writes (the arg is the system id)
  [PRODUCTION_WRITES_SHEET]: { get label() { return t("Production writes"); }, render: (id) => createElement(ProductionWritesSheet, { id: String(id) }) },
  // batch 9
  person: { get label() { return t("Person"); }, render: renderPerson },
  invite: { get label() { return t("Invite a person"); }, render: renderInvite },
  balance: { get label() { return t("Balance the work"); }, render: renderBalance },
  delegations: { get label() { return t("Delegations"); }, render: renderDelegations },
  "team-roles": { get label() { return t("Team roles"); }, render: renderTeamAccess },
  // batch 7a
  golden: { label: t("Golden record"), render: (id) => createElement(GoldenSheet, { id: String(id) }) },
  // batch 7b
  term: { get label() { return t("Glossary term"); }, render: (arg) => createElement(TermSheet, { arg }) },
  // batch 11b
  ...ADMIN_SHEETS,
  // batch 3
  ...RUN_SHEETS,
  // batch 6
  rule: { get label() { return t("Rule"); }, render: (arg) => createElement(RuleSheet, { arg: arg as { id: string } }) },
  "library-rule": { get label() { return t("Rule"); }, render: (arg) => createElement(LibraryRuleSheet, { arg: arg as { id: string } }) },
  "precision-policy": { get label() { return t("Precision floor"); }, render: () => createElement(PolicySheet) },
  "key-scenario": { get label() { return t("New key forecast"); }, render: (a) => createElement(ScenarioSheet, { arg: a as { target?: string; source?: string } | null }) },
  "key-override": { get label() { return t("Decide a number"); }, render: (a) => createElement(OverrideSheet, { arg: a as Parameters<typeof OverrideSheet>[0]["arg"] }) },
  "key-rule": { get label() { return t("Change a mapping rule"); }, render: (a) => createElement(RuleSheet2, { arg: a as Parameters<typeof RuleSheet2>[0]["arg"] }) },
  "term-word": { get label() { return t("Add a word"); }, render: (a) => createElement(TermWordSheet, { arg: a as Parameters<typeof TermWordSheet>[0]["arg"] }) },
  "description-template": { get label() { return t("Description standard"); }, render: (a) => createElement(TemplateSheet, { arg: a as Parameters<typeof TemplateSheet>[0]["arg"] }) },
  // phase 2 wave 3
  "open-documents": { get label() { return t("Open documents"); }, render: (a) => createElement(OpenDocumentsSheet, { arg: a as Parameters<typeof OpenDocumentsSheet>[0]["arg"] }) },
  "dormant-records": { get label() { return t("Dormant records"); }, render: (a) => createElement(DormantSheet, { arg: a as Parameters<typeof DormantSheet>[0]["arg"] }) },
  // phase 2 wave 5
  "rule-gate-review": { get label() { return t("Sample review"); }, render: (a) => createElement(GateReviewSheet, { arg: a as { id: string } }) },
  "attribute-review": { get label() { return t("Attributes found in text"); }, render: (a) => createElement(AttributeReviewSheet, { arg: a as { module: string; runId: string } }) },
  "rule-layer-edit": { get label() { return t("Rule layer"); }, render: (a) => createElement(LayerEntrySheet, { arg: a as Parameters<typeof LayerEntrySheet>[0]["arg"] }) },
  // phase 2 wave 6
  "report-rebuild": { get label() { return t("Rebuild and check"); }, render: (a) => createElement(RebuildSheet, { arg: a as RebuildArg }) },
  // batch 4
  ...workSheets,
};
