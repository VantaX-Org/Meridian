"use client";

import { useQuery } from "@tanstack/react-query";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { listPlans, moveKeys, type MovePlan } from "@/lib/api/next/move";
import { t } from "@/lib/v2/i18n";
import { Button, Card, DataTable, FieldChip } from "@/ui/kit";
import { Gate, humanize } from "../common";

/** GET /migration/move/plans: plans built before, newest first; open one to carry on from its plan step. */
export function Plans({ onOpen }: { onOpen: (id: string) => void }) {
  const q = useQuery({ queryKey: ["next", "move", "plans"], queryFn: listPlans });
  const sys = useQuery({ queryKey: moveKeys.systems, queryFn: getSystemsExtended });
  const name = (id: string) => sys.data?.find((s) => s.id === id)?.name ?? id;
  const plans = q.data ?? [];
  const status = (p: MovePlan) => (p.status === "ready" ? t("Ready") : p.status === "building" ? t("Being built") : t("Failed"));
  if (!q.isLoading && !q.isError && !plans.length) return null;
  return (
    <Card title={t("Plans already built")} sub={t("Open a plan to carry on where it stopped.")}>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the move plans")}>
        <DataTable<MovePlan>
          id="move-plans"
          label={t("Plans already built")}
          rows={plans}
          rowKey={(p) => p.id}
          columns={[
            { key: "s", label: t("From"), render: (p) => (p.source ? name(p.source) : (p.source_profile?.file_name ?? t("A profiled file or database"))) },
            { key: "t", label: t("To"), render: (p) => name(p.target) },
            { key: "m", label: t("Objects"), render: (p) => p.modules.map((m) => <FieldChip key={m} code={m} description={humanize(m)} />) },
            { key: "d", label: t("Mode"), render: (p) => (p.mode === "cleansed" ? t("Cleansed") : t("As is")) },
            { key: "w", label: t("Waves"), render: (p) => p.waves.length },
            { key: "st", label: t("Status"), render: status },
            { key: "o", label: "", render: (p) => <Button title={t("Open this plan at its plan step.")} onClick={() => onOpen(p.id)}>{t("Open plan")}</Button> },
          ]}
        />
      </Gate>
    </Card>
  );
}
