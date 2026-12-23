"use client";

/** Evidence for a wave under the certificates: its packs by stage, and the key that signs them. */
import { useMutation } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { downloadPublicKey } from "@/lib/api/v2/evidence";
import { formatInt } from "@/lib/format";
import { Badge, Button, DataTable, EmptyState, useToast } from "@/ui/kit";
import { useState } from "react";
import { Gate, when } from "./common";
import { EvidenceSheet } from "./EvidenceSheet";
import { stageName } from "./forecastText";
import { usePacks, useSigningKeys } from "./hooks";
import type { PackSummary } from "@/lib/api/v2/evidence";

export function WaveEvidence({ waveId }: { waveId: string }) {
  const packs = usePacks({ wave_id: waveId });
  const keys = useSigningKeys();
  const can = useCan();
  const toast = useToast();
  const [open, setOpen] = useState<PackSummary | null>(null);
  const key = keys.data?.items.find((k) => k.active);
  const dl = useMutation({ mutationFn: (id: string) => downloadPublicKey(id), onError: (e) => toast(errorSentence(e, t("The public key could not be downloaded.")), "bad") });
  const off = packs.isError && (packs.error as { response?: { status?: number } } | null)?.response?.status === 404;
  if (off) return null;
  const items = packs.data?.items ?? [];
  return (
    <Gate loading={packs.isLoading || keys.isLoading} error={packs.isError || keys.isError} retry={() => { void packs.refetch(); void keys.refetch(); }} what={t("the evidence")}>
      <div className="mx-col">
        {key ? <p>{t("Signing key")}: <code className="w4-mono">{key.fingerprint}</code> <Button variant="ghost" disabled={!can("view") || dl.isPending} title={can("view") ? undefined : roleReason("view")} onClick={() => dl.mutate(key.id)}>{t("Download public key")}</Button></p> : null}
        {items.length ? (
          <DataTable<PackSummary> label={t("Evidence packs of this wave")} height={220} rows={items} rowKey={(p) => p.id} onSelect={setOpen} columns={[
            { key: "s", label: t("Stage"), render: (p) => stageName(p.stage) },
            { key: "e", label: t("Edition"), render: (p) => (p.edition === "landed" ? t("After landing") : t("At handover")) },
            { key: "f", label: t("File"), render: (p) => p.filename },
            { key: "r", label: t("Records"), align: "end", render: (p) => formatInt(p.records) },
            { key: "v", label: t("Status"), render: (p) => <Badge tone={p.last_verified?.ok === false ? "stop" : p.edition === "landed" && p.totals_agree === false ? "watch" : "go"}>{p.last_verified?.ok === false ? t("Verification failed") : p.edition === "landed" && p.totals_agree === false ? t("Landed with differences") : t("Signed")}</Badge> },
            { key: "d", label: t("Date"), render: (p) => when(p.created_at) },
          ]} />
        ) : <EmptyState heading={t("No evidence pack yet")} body={t("A pack is signed for each load file that is handed over.")} />}
        <EvidenceSheet pack={open} onClose={() => setOpen(null)} />
      </div>
    </Gate>
  );
}
