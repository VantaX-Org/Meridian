"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getConfigHealth, getConfigInventory, getConfigLicence } from "@/lib/api/v2/config";
import type { ConfigElement } from "@/lib/api/config-intelligence";
import { t } from "@/lib/v2/i18n";
import { fixed, whole } from "@/lib/v2/format";
import { BarList, Button, Card, DataTable, EmptyState, FieldChip } from "@/ui/kit";
import { Gate, when } from "./shared";

const USE: Record<string, () => string> = { active: () => t("Active"), underutilised: () => t("Underused"), minimal: () => t("Minimal use"), dormant: () => t("Dormant"), ghost: () => t("Never used") };
const statusName = (s: string): string => (USE[s] ?? (() => s))();

/**
 * Configuration health of this system's latest read: the score per SAP module (GET /config/health-score), how much of
 * the configured customising is used (GET /config/licence-utilisation) and every configuration element with its use
 * (GET /config/inventory).
 */
export function ConfigHealthCard({ system }: { system: string }) {
  const fx = useFixture();
  const health = useQuery({ queryKey: ["v2", "config-health", fx, system] as const, queryFn: () => getConfigHealth(system), retry: false });
  const lic = useQuery({ queryKey: ["v2", "config-licence", fx, system] as const, queryFn: () => getConfigLicence(system), retry: false });
  const inv = useQuery({ queryKey: ["v2", "config-inventory", fx, system] as const, queryFn: () => getConfigInventory(system), retry: false });
  const [mod, setMod] = useState<string | null>(null);
  return (
    <>
      <Card title={t("Configuration health")} sub={t("A score per SAP module from the findings of the latest configuration read.")}>
        <Gate q={health} empty={null}>
          {(d) => d.scores.length === 0 ? <EmptyState heading={t("No health scores yet")} body={t("Read the configuration of this system to score it.")} /> : (
            <BarList label={t("Configuration health by module")} items={[...d.scores].sort((a, b) => a.chs - b.chs).map((s) => ({
              id: s.module, label: s.module.toUpperCase(), value: s.chs, display: fixed(s.chs, 1),
              sev: s.critical_count > 0 ? "critical" : s.high_count > 0 ? "high" : undefined,
            }))} />
          )}
        </Gate>
      </Card>
      <Card title={t("Configuration in use")} sub={t("The share of configured elements that carried transactions in the latest read.")}>
        <Gate q={lic} empty={null}>
          {(d) => d.modules.length === 0 ? <EmptyState heading={t("No usage figures yet")} body={t("Read the configuration of this system to measure its use.")} /> : (
            <DataTable label={t("Configuration use by module")} rows={d.modules} rowKey={(r) => r.module} height={260} columns={[
              { key: "module", label: t("Module"), render: (r) => r.module.toUpperCase() },
              { key: "el", label: t("Elements"), align: "end" as const, render: (r) => whole(r.total_config_elements) },
              { key: "tx", label: t("Transactions"), align: "end" as const, render: (r) => whole(r.total_transactions) },
              { key: "pct", label: t("In use"), align: "end" as const, sort: (r) => r.utilisation_pct, render: (r) => `${fixed(r.utilisation_pct, 1)}%` },
              { key: "status", label: t("Status"), render: (r) => statusName(r.status) },
              { key: "open", label: "", render: (r) => <Button variant="ghost" aria-pressed={mod === r.module} onClick={() => setMod(mod === r.module ? null : r.module)} title={t("Show the elements of this module")}>{mod === r.module ? t("All elements") : t("Show elements")}</Button> },
            ]} />
          )}
        </Gate>
      </Card>
      <Card title={mod ? t("Configuration elements of {name}", { name: mod.toUpperCase() }) : t("Configuration elements")} sub={t("Each configured element, the SAP table it lives in and when it was last used.")}>
        <Gate q={inv} empty={null}>
          {(d) => {
            const rows = mod ? d.elements.filter((e) => e.module === mod) : d.elements;
            return rows.length === 0 ? <EmptyState heading={t("No configuration elements")} body={t("Read the configuration of this system to list its elements.")} /> : (
              <DataTable<ConfigElement> label={t("Configuration elements")} rows={rows} rowKey={(e) => `${e.module}-${e.element_type}-${e.element_value}`} height={320} columns={[
                { key: "module", label: t("Module"), render: (e) => e.module.toUpperCase() },
                { key: "value", label: t("Element"), render: (e) => <FieldChip code={e.element_value} description={e.element_type} /> },
                { key: "table", label: t("SAP table"), render: (e) => <FieldChip code={e.sap_reference_table} description={t("Holds this element")} /> },
                { key: "tx", label: t("Transactions"), align: "end" as const, sort: (e) => e.transaction_count, render: (e) => whole(e.transaction_count) },
                { key: "last", label: t("Last used"), render: (e) => (e.last_seen ? when(e.last_seen) : t("Never")) },
                { key: "status", label: t("Status"), render: (e) => statusName(e.status) },
              ]} />
            );
          }}
        </Gate>
      </Card>
    </>
  );
}
