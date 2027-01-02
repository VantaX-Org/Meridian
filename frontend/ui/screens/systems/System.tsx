"use client";

import { useCrumbs } from "@/ui/screens/flow";
import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { testSystemConnection } from "@/lib/api/v2/runs";
import { runKeys, useSystemsExtended } from "@/lib/v2/runs-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, EmptyState, ErrorState, PageHeader, Skeleton, TabPanel, Tabs, useAletheiaScope, useTab, useToast } from "@/ui/kit";
import { ConfigTab } from "./ConfigTab";
import { ConnectionTab } from "./ConnectionTab";
import { CustomTab } from "./CustomTab";
import { DesignTab } from "./DesignTab";
import { ExtractionsTab } from "./ExtractionsTab";
import { InterfacesTab } from "./InterfacesTab";
import { OverridesCard } from "./OverridesCard";
import { PilotTab } from "./PilotTab";
import { ReferenceTab } from "./ReferenceTab";
import { Health, envLabel, errMsg, typeLabel, when } from "./shared";
import { ProductionWrites } from "./ProductionWrites";
import { SystemSection } from "./SystemSection";
import "./systems.css";
import { WriteCredential } from "./WriteCredential";

/** In the order of the job: how Meridian reaches the system, what was read, what it holds, then the checks measured on it. */
const TABS = ["connection", "extractions", "config", "pilot"] as const;
type Tab = (typeof TABS)[number];
/** The eight tabs before the regroup: an old `?tab=` link opens the tab that holds it and jumps to its section. */
export const OLD_TABS: Record<string, Tab> = { interfaces: "connection", design: "config", custom: "config", reference: "pilot" };

export function System({ id }: { id: string }) {
  const crumbs = useCrumbs();
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const q = useSystemsExtended();
  const qc = useQueryClient();
  const toast = useToast();
  const raw = useSearchParams().get("tab") ?? "";
  const [tab, setTab] = useTab(TABS, OLD_TABS[raw] ?? "extractions");
  const [busy, setBusy] = useState(false);
  const sys = q.data?.find((s) => s.id === id);
  const jump = sys && OLD_TABS[raw] ? raw : null;
  useEffect(() => {
    if (!jump) return;
    const el = document.getElementById(`system-section-${jump}`);
    el?.scrollIntoView?.({ block: "start" });
    el?.focus({ preventScroll: true });
  }, [jump]);

  useAletheiaScope({
    key: `system-${id}`,
    label: t("Asking about {name}", { name: sys?.name ?? t("this system") }),
    suggestions: [t("Is this system healthy?"), t("When did it last sync?")],
    answer: (prompt) => (prompt === t("When did it last sync?")
      ? { text: t("Last sync: {when}.", { when: when(sys?.last_sync_at) }) }
      : { text: t("Health: {h}.", { h: sys?.health_status ?? t("unknown") }) }),
  });

  if (q.isLoading) return <Skeleton lines={8} label={t("Loading the system")} />;
  if (q.isError) return <ErrorState heading={t("This system could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!sys) return <EmptyState heading={t("System not found")} body={t("It may have been removed.")} action={<Button variant="primary" href={href("/s")}>{t("Back to systems")}</Button>} />;

  const test = async () => {
    setBusy(true);
    try {
      const r = await testSystemConnection(id);
      toast(r.connected ? t("{name} answered.", { name: sys.name }) : t("{name} did not answer: {why}", { name: sys.name, why: r.message }), r.connected ? "good" : "bad");
      await qc.invalidateQueries({ queryKey: runKeys.systems(fx) });
    } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(false); }
  };
  const label: Record<Tab, string> = {
    connection: t("Connection"), extractions: t("Extractions"), config: t("Configuration"), pilot: t("Checks and pilot"),
  };
  const sf = sys.system_type === "successfactors";
  return (
    <>
      <PageHeader crumbs={crumbs("systems",sys.name)}
        title={sys.name}
        context={`${typeLabel(sys.system_type)} - ${envLabel(sys.environment)}`}
        actions={<>
          <Health value={sys.health_status} lastSync={sys.last_sync_at ?? null} />
          <Button variant="secondary" disabled={busy} title={busy ? t("The check is running.") : undefined} onClick={() => void test()}>{busy ? t("Testing") : t("Test connection")}</Button>
          <Button variant="ghost" href={href("/s")}>{t("All systems")}</Button>
        </>}
      />
      <ProductionWrites s={sys} full />
      <Tabs idBase="system" label={t("System sections")} items={TABS.map((x) => ({ id: x, label: label[x] }))} value={tab} onChange={(id) => setTab(id as Tab)} />
      <TabPanel idBase="system" value={tab} className="sy-panel">
        {tab === "connection" ? <>
          <SystemSection id="connection" title={t("Connection settings")}><ConnectionTab s={sys} /><WriteCredential id={id} name={sys.name} />{sf ? <OverridesCard id={id} /> : null}</SystemSection>
          <SystemSection id="interfaces" title={t("SAP interfaces")}><InterfacesTab id={id} /></SystemSection>
        </> : null}
        {tab === "extractions" ? <ExtractionsTab id={id} source={sys.role !== "target"} /> : null}
        {tab === "config" ? <>
          <SystemSection id="config" title={t("Customising")}><ConfigTab id={id} sf={sf} /></SystemSection>
          <SystemSection id="design" title={t("Source design")}><DesignTab id={id} /></SystemSection>
          <SystemSection id="custom" title={t("Custom objects")}><CustomTab id={id} /></SystemSection>
        </> : null}
        {tab === "pilot" ? <>
          <SystemSection id="reference" title={t("Reference files")}><ReferenceTab id={id} /></SystemSection>
          <SystemSection id="pilot" title={t("Pilot")}><PilotTab id={id} /></SystemSection>
        </> : null}
      </TabPanel>
    </>
  );
}
