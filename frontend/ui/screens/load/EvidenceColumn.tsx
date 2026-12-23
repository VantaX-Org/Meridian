"use client";

/** The Evidence column of the Load files table: the state of each file's signed pack, with Build now for a file that has none. */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { roleReason, useCan } from "@/lib/permissions";
import { errorSentence } from "@/lib/api/v2/client";
import { t } from "@/lib/v2/i18n";
import { buildPack, type PackSummary } from "@/lib/api/v2/evidence";
import { Badge, Button, useToast } from "@/ui/kit";
import { EvidenceSheet } from "./EvidenceSheet";
import { invalidateLoad, usePacks } from "./hooks";

/** The pack that speaks for an export: the landed edition when there is one, else the handover. */
export const packOf = (packs: PackSummary[], exportId: string): PackSummary | undefined =>
  packs.filter((p) => p.export_id === exportId).sort((a, b) => (a.edition === b.edition ? b.created_at.localeCompare(a.created_at) : a.edition === "landed" ? -1 : 1))[0];

/** Wraps the state in one hook so the table can add the column or leave it out when the feature is off (the list answers 404). */
export function useEvidenceColumn(runId: string) {
  const q = usePacks({ run_id: runId });
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const [open, setOpen] = useState<PackSummary | null>(null);
  const [building, setBuilding] = useState<string[]>([]);
  const off = q.isError && (q.error as { response?: { status?: number } } | null)?.response?.status === 404;
  const build = useMutation({
    mutationFn: (id: string) => buildPack(id),
    onSuccess: (_r, id) => { setBuilding((b) => [...b, id]); toast(t("The evidence pack is being built."), "info"); invalidateLoad(qc); },
    onError: (e) => toast(errorSentence(e, t("The evidence pack could not be built.")), "bad"),
  });
  const cell = (exportId: string) => {
    if (q.isLoading) return t("Loading");
    if (q.isError) return <Button variant="ghost" onClick={() => void q.refetch()}>{t("Try again")}</Button>;
    const p = packOf(q.data?.items ?? [], exportId);
    if (!p) {
      if (building.includes(exportId)) return <Badge tone="info">{t("Building")}</Badge>;
      return <span className="w4-open"><Badge tone="neutral">{t("Not built")}</Badge> <Button variant="ghost" disabled={!can("export") || build.isPending} title={can("export") ? undefined : roleReason("export")} onClick={() => build.mutate(exportId)}>{t("Build now")}</Button></span>;
    }
    const label = p.edition === "landed" ? (p.totals_agree === false ? t("Landed with differences") : t("Landed and agreed")) : `${t("Signed")} ${p.manifest_sha256.slice(0, 8)}`;
    return <Button variant="ghost" title={t("Open the evidence pack")} onClick={() => setOpen(p)}><Badge tone={p.edition === "landed" && p.totals_agree === false ? "watch" : "go"}>{label}</Badge></Button>;
  };
  return { off, cell, sheet: <EvidenceSheet pack={open} onClose={() => setOpen(null)} /> };
}
