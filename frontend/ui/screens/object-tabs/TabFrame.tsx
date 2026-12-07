"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { withFixture, useFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useLandscape } from "@/lib/v2/queries";
import { usePortfolio } from "@/lib/api/next/portfolio";
import { cycleHints, objectPath as rowPath, stepLabel } from "@/ui/screens/home/links";
import { CycleStepper, PageHeader, useAletheiaScope, type AletheiaAnswer } from "@/ui/kit";
import type { ObjectRun } from "@/ui/screens/object/useObjectRun";
import { EXTENSION_MODULES } from "@/lib/api/v2/extensions";

export type Tab = "records" | "record" | "trend" | "runs" | "fixes" | "rules" | "golden" | "glossary" | "lineage" | "profile" | "extensions" | "readiness" | "processes" | "design" | "source-config";

/** The sub-screens of an object, in the order the strip shows them. `path` is relative to the object's own route. */
export const TABS: { id: Tab; path: string; label: () => string }[] = [
  { id: "records", path: "records", label: () => t("Records") },
  { id: "trend", path: "trend", label: () => t("Trend") },
  { id: "runs", path: "runs", label: () => t("Runs") },
  { id: "fixes", path: "fixes", label: () => t("Fixes") },
  { id: "rules", path: "rules", label: () => t("Rules") },
  { id: "golden", path: "golden", label: () => t("Golden records") },
  { id: "glossary", path: "glossary", label: () => t("Glossary") },
  { id: "lineage", path: "lineage", label: () => t("Lineage") },
  { id: "profile", path: "profile", label: () => t("Profile") },
  { id: "extensions", path: "extensions", label: () => t("Extensions") },
  { id: "source-config", path: "source-config", label: () => t("Source config") },
  { id: "readiness", path: "readiness", label: () => t("Readiness") },
  { id: "processes", path: "processes", label: () => t("Processes") },
];

export const objectPath = (system: string, module: string, sub = "") => `/o/${system}/${module.replace(/_/g, "-")}${sub ? `/${sub}` : ""}`;

/** Registers the shell chat for this sub-screen, scoped to the object. */
export function useTabChat(system: string, module: string, tab: Tab, label: string, suggestions: string[], answer: (prompt: string) => AletheiaAnswer) {
  useAletheiaScope({ key: `${system}/${module}/${tab}`, label: t("Asking about {object}", { object: label }), suggestions, answer });
}

const VISIBLE: Tab[] = ["records", "rules", "fixes", "trend"];

/** Overview plus four sub-screens in the strip; the rest sit under More, still links in the page. */
export function ObjectTabNav({ o, system, module, active }: { o: ObjectRun; system: string; module: string; active: Tab | "overview" | "analysis" }) {
  useInterfaceLang();
  const fx = useFixture();
  const link = (sub: string) => withFixture(o.hrefWith(objectPath(system, module, sub)), fx);
  const shown = [{ id: "overview" as const, path: "", label: () => t("Overview") }, ...VISIBLE.map((id) => TABS.find((x) => x.id === id)!)];
  // extensions exist only where a record is extended to plants, company codes or sales areas
  const rest: { id: Tab | "analysis"; path: string; label: () => string }[] = [{ id: "analysis", path: "analysis", label: () => t("Analysis") }, ...TABS.filter((x) => !VISIBLE.includes(x.id) && (x.id !== "extensions" || EXTENSION_MODULES.includes(module.replace(/-/g, "_"))))];
  const inMore = rest.some((x) => x.id === active);
  return (
    <nav className="mx-links mx-objtabs" aria-label={t("Object screens")}>
      {shown.map((x) => (
        <Link key={x.id} className="mx-btn" data-variant={active === x.id ? "primary" : "ghost"} href={link(x.path)} aria-current={active === x.id ? "page" : undefined}>{x.label()}</Link>
      ))}
      <details className="mx-objmore" data-active={inMore ? "" : undefined}>
        <summary className="mx-btn" data-variant={inMore ? "primary" : "ghost"}>{t("More")}</summary>
        <div className="mx-menu">
          {rest.map((x) => (
            <Link key={x.id} className="mx-menuitem" href={link(x.path)} aria-current={active === x.id ? "page" : undefined}>{x.label()}</Link>
          ))}
        </div>
      </details>
    </nav>
  );
}

/** The clean cycle for this object at its newest run. Shows nothing until the portfolio row is known. */
export function ObjectCycle({ system, module }: { system: string; module: string }) {
  const pf = usePortfolio({}, true);
  const land = useLandscape(null);
  const systems = land.data?.systems ?? [];
  const row = pf.data?.objects.find((r) => rowPath(r, systems) === objectPath(system, module));
  if (!row) return null;
  return <CycleStepper label={t("Clean cycle")} step={row.step ?? null} hints={cycleHints(row)} labels={{ pull: stepLabel("pull"), clean: stepLabel("clean"), upload: stepLabel("upload"), score: stepLabel("score"), compare: stepLabel("compare") }} />;
}

/** Header, the strip of sub-screens, and the Ask Aletheia button shared by every object sub-screen. */
export function TabFrame({ o, system, module, tab, title, actions, children }: {
  o: ObjectRun; system: string; module: string; tab: Tab; title: string; actions?: ReactNode; children: ReactNode;
}) {
  useInterfaceLang();
  const fx = useFixture();
  const active = tab === "record" ? "records" : tab === "design" ? "processes" : tab;
  return (
    <>
      <PageHeader
        title={title}
        context={<>{o.label}{", "}{o.systemName}</>}
        crumbs={[{ label: t("Objects"), href: withFixture("/o", fx) }, { label: o.systemName }, { label: o.label, href: withFixture(o.hrefWith(objectPath(system, module), {}), fx) }, { label: title }]}
        stepper={tab === "runs" || tab === "fixes" ? <ObjectCycle system={system} module={module} /> : undefined}
        actions={<>
          {actions}
        </>}
      />
      <ObjectTabNav o={o} system={system} module={module} active={active} />
      {children}
    </>
  );
}
