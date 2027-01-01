"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { t } from "@/lib/v2/i18n";
import { roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { downloadCollectionTemplate, getMappingPacks, type TargetTemplate } from "@/lib/api/v2/migration";
import { Button, Card, EmptyState, ErrorState, Field, Select, Skeleton, Toggle, useToast } from "@/ui/kit";

/** Data the source does not hold: a template per writable set of a SuccessFactors destination, read from its own
 * catalogue, with help, dropdowns of its live values and, through a mapping pack, the source values written in. */
export function CollectionTemplate({ module, kept }: { module: string; kept: TargetTemplate[] }) {
  const fx = useFixture();
  const can = useCan();
  const toast = useToast();
  const mayExport = can("export");
  const sys = useQuery({ queryKey: ["v2", "systems", fx], queryFn: getSystemsExtended, staleTime: 30000 });
  const packs = useQuery({ queryKey: ["ui", "load", fx, "mapping-packs"], queryFn: getMappingPacks, staleTime: 60000 });
  const dests = (sys.data ?? []).filter((s) => s.system_type === "successfactors");
  const [dest, setDest] = useState("");
  const [all, setAll] = useState(false);
  const [pack, setPack] = useState("");
  const [prefill, setPrefill] = useState(false);
  const [rebase, setRebase] = useState("");
  const chosen = dest || dests[0]?.id || "";
  const get = useMutation({
    mutationFn: () => downloadCollectionTemplate(module, { destinationSystemId: chosen, allEntities: all, pack: pack || undefined, prefillLatest: prefill, rebaseTemplateId: rebase || undefined }),
    onSuccess: () => toast(t("Template downloaded"), "good"),
    onError: (e) => toast(errorSentence(e, t("The template could not be built")), "bad"),
  });

  return (
    <Card title={t("Collect data the source does not hold")} sub={t("One sheet per writable object of the destination, with its own headers, help and dropdowns")}>
      {sys.isLoading ? <Skeleton lines={3} label={t("Loading the destinations")} /> : sys.isError ? (
        <ErrorState heading={t("The systems could not be loaded")} retryLabel={t("Retry")} onRetry={() => void sys.refetch()} />
      ) : !dests.length ? (
        <EmptyState heading={t("No SuccessFactors destination yet")} body={t("Connect the SuccessFactors system the data goes to. The template is read from its own metadata.")} />
      ) : (
        <>
          <div className="mx-links">
            <Field label={t("Destination")}><Select value={chosen} onChange={(e) => setDest(e.target.value)} options={dests.map((s) => ({ value: s.id, label: s.name }))} /></Field>
            <Field label={t("Prefill through")}>
              <Select value={pack} onChange={(e) => { setPack(e.target.value); if (!e.target.value) setPrefill(false); }} disabled={packs.isError}
                options={[{ value: "", label: t("No prefill") }, ...(packs.data?.packs ?? []).map((p) => ({ value: p.pack, label: p.title || p.pack }))]} />
            </Field>
            <Field label={t("Headers")}>
              <Select value={rebase} onChange={(e) => setRebase(e.target.value)}
                options={[{ value: "", label: t("From the destination's metadata") }, ...kept.map((k) => ({ value: k.id, label: t("From {name}, version {v}", { name: k.name, v: k.version }) }))]} />
            </Field>
          </div>
          <div className="mx-links">
            <Toggle label={t("Every object of the destination")} checked={all} onChange={setAll} />
            <Toggle label={t("Write in the values of the latest run")} checked={prefill} onChange={setPrefill} disabled={!pack}
              title={pack ? undefined : t("Pick a mapping pack first: the source values go through it.")} />
            <Button variant="secondary" onClick={() => get.mutate()} disabled={!mayExport || !chosen || get.isPending}
              title={!mayExport ? roleReason("export") : get.isPending ? t("Reading the destination and building the file.") : t("Required cells left blank are marked to fill.")}>
              {get.isPending ? t("Working…") : t("Download the template")}
            </Button>
          </div>
          {packs.isError ? <p className="mx-muted">{t("The mapping packs could not be loaded, so the template comes without prefill.")}</p> : null}
        </>
      )}
    </Card>
  );
}
