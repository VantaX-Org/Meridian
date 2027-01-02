"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { deleteReference, getReferenceLists, uploadReference } from "@/lib/api/v2/admin";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { Button, Card, Confirm, DataTable, FieldChip, ImportDialog, useToast } from "@/ui/kit";
import { errMsg, Gate, when } from "./shared";

type Kind = "postal-codes" | "bic";
const KINDS: { kind: Kind; title: () => string; hint: () => string }[] = [
  { kind: "postal-codes", title: () => t("Postal codes"), hint: () => t("A CSV of country, postcode, city and region. Loading a country replaces that country only.") },
  { kind: "bic", title: () => t("Bank identifier codes"), hint: () => t("A CSV of BIC codes for bank checks.") },
];

export function ReferenceTab({ id }: { id: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const me = useV2Session();
  const [imp, setImp] = useState<Kind | null>(null);
  const [del, setDel] = useState<Kind | null>(null);
  const q = useQuery({ queryKey: ["v2", "reference-lists", fx, id] as const, queryFn: () => getReferenceLists(id), retry: false });
  const can = me.can("manage_systems");
  const refresh = () => qc.invalidateQueries({ queryKey: ["v2"] });
  const remove = async () => {
    const k = del; setDel(null);
    if (!k) return;
    try { await deleteReference(id, k); toast(t("Reference list removed."), "good"); await refresh(); } catch (e) { toast(errMsg(e), "bad"); }
  };
  return (
    <div className="mx-col">
      <ImportDialog open={imp !== null} onClose={() => setImp(null)} label={t("Upload a reference list")} closeLabel={t("Close")}
        accept=".csv,text/csv" fileLabel={t("Reference file")} hint={imp === "postal-codes" ? t("Columns: country, postcode, city, region. City and region are optional.") : t("Drop a CSV reference list.")} target={t("PROD")}
        apply={async (f) => { if (imp) await uploadReference(id, imp, await f.text()); await refresh(); return t("Reference list loaded."); }} />
      <Gate q={q}>
        {(lists) => (
          <>
            {KINDS.map((k) => {
              const have = lists.find((l) => l.kind === k.kind);
              return (
                <Card key={k.kind} title={k.title()} sub={k.hint()} action={can ? <span className="mx-links">
                  <Button variant="secondary" onClick={() => setImp(k.kind)}>{have ? t("Replace") : t("Upload")}</Button>
                  {have ? <Button variant="ghost" onClick={() => setDel(k.kind)}>{t("Remove")}</Button> : null}
                </span> : undefined}>
                  {have ? (
                    <>
                      <p>{t("{n} records", { n: whole(have.records) })}{have.loaded_at ? ` ${t("Loaded {when}.", { when: when(have.loaded_at) })}` : null}</p>
                      {have.by_country?.length ? (
                        <DataTable label={t("Rows per country")} rows={have.by_country} rowKey={(r) => r.country} height={Math.min(240, 40 + have.by_country.length * 36)} columns={[
                          { key: "country", label: t("Country"), render: (r) => <FieldChip code={r.country} /> },
                          { key: "records", label: t("Rows"), align: "end" as const, sort: (r) => r.records, render: (r) => whole(r.records) },
                          { key: "loaded", label: t("Loaded"), render: (r) => when(r.loaded_at) },
                        ]} />
                      ) : <p className="mx-links">{have.countries.map((c) => <FieldChip key={c} code={c} />)}</p>}
                      {k.kind === "postal-codes" ? <p className="mx-muted">{t("Addresses in other countries are not judged.")}</p> : null}
                    </>
                  ) : <p className="mx-muted">{t("Not loaded. Checks that need this list are skipped.")}</p>}
                </Card>
              );
            })}
          </>
        )}
      </Gate>
      <Confirm open={del !== null} title={t("Remove this reference list?")} confirmLabel={t("Remove")} cancelLabel={t("Cancel")} danger onConfirm={() => void remove()} onCancel={() => setDel(null)}>
        {t("Checks that use it stop running. A list used by an enabled rule cannot be removed.")}
      </Confirm>
    </div>
  );
}
