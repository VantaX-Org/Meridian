"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { addFieldMapping, decideValueEntry, deleteFieldMapping, deleteValueEntry, saveValueMap, seedFieldMap, updateFieldMapping, type FieldMapping, type ValueEntry } from "@/lib/api/v2/migration";
import { ActionMenu, Button, Card, Confirm, DataTable, EmptyState, Field, FieldChip, Input, PageHeader, Select, StatTile, Tabs, Toggle, useAletheiaScope, useToast } from "@/ui/kit";
import { Gate, humanize, when, useBack } from "./common";

/** Where a mapping came from, in words: the engine writes identity, sap_standard or steward. */
export const originLabel = (o: string | null | undefined): string =>
  o === "identity" ? t("Same field") : o === "sap_standard" ? t("SAP standard") : o === "steward" ? t("Steward")
    : o === "behaviour" ? t("Behaviour") : o === "key" ? t("Same key") : o === "name" ? t("Same name") : o === "manual" ? t("Steward") : o ? humanize(o) : "";
import { invalidateLoad, useCustomerFields, useFieldMap, useLoadPlan, useValueMap } from "./hooks";
import type { FieldMapping as CustomerField } from "@/lib/api/field-mappings";
import { useCrumbs, Flow, LOAD_STEPS } from "@/ui/screens/flow";

const DEST = [{ value: "s4hana", label: "S/4HANA" }, { value: "ecc", label: "ECC" }];

/** Field map and value map between source and target: confirm, add, seed, approve, delete. */
export function Maps() {
  useInterfaceLang();
  const back = useBack();
  const qc = useQueryClient();
  const toast = useToast();
  const plan = useLoadPlan();
  const mods = (plan.data?.objects ?? []).map((o) => o.module);
  const [pick, setPick] = useState("");
  const mod = pick || (mods.includes("material_master") ? "material_master" : mods[0]) || "material_master";
  const [dest, setDest] = useState("s4hana");
  const [tab, setTab] = useState("fields");
  const [vf, setVf] = useState("MARA.MTART");
  const [add, setAdd] = useState({ source: "", table: "", field: "" });
  const [vadd, setVadd] = useState({ source: "", target: "", note: "" });
  const fm = useFieldMap(mod, dest);
  const vm = useValueMap(mod, vf);
  const cf = useCustomerFields(mod);
  const custom = cf.data?.mappings ?? [];
  const bad = () => toast(t("The action failed"), "bad");
  const done = (msg: string) => () => { toast(msg, "good"); invalidateLoad(qc); };
  const confirm = useMutation({ mutationFn: (x: { id: string; on: boolean }) => updateFieldMapping(x.id, { is_confirmed: x.on }), onSuccess: () => invalidateLoad(qc), onError: bad });
  const drop = useMutation({ mutationFn: (id: string) => deleteFieldMapping(id), onSuccess: done(t("Mapping deleted")), onError: bad });
  const seed = useMutation({ mutationFn: () => seedFieldMap(mod, dest), onSuccess: done(t("Map proposed from the dictionary")), onError: bad });
  const create = useMutation({ mutationFn: () => addFieldMapping({ module: mod, dest_system_type: dest, source_field: add.source, dest_table: add.table, dest_field: add.field }), onSuccess: () => { setAdd({ source: "", table: "", field: "" }); done(t("Mapping added"))(); }, onError: bad });
  const decide = useMutation({ mutationFn: (x: { id: string; d: "approve" | "reject" }) => decideValueEntry(x.id, x.d), onSuccess: done(t("Decision saved")), onError: bad });
  const addV = useMutation({ mutationFn: () => saveValueMap(mod, vf, [{ source_value: vadd.source, target_value: vadd.target, note: vadd.note || undefined }]), onSuccess: () => { setVadd({ source: "", target: "", note: "" }); done(t("Value mapping proposed. A second person approves it."))(); }, onError: bad });
  const dropV = useMutation({ mutationFn: (id: string) => deleteValueEntry(id), onSuccess: done(t("Value deleted")), onError: bad });
  const [ask, setAsk] = useState<{ kind: "field" | "value"; id: string; name: string } | null>(null);
  const remove = () => { if (ask) (ask.kind === "field" ? drop : dropV).mutate(ask.id); setAsk(null); };
  const maps = fm.data?.mappings ?? [];
  const values = vm.data?.entries ?? [];
  const open = maps.filter((m) => !m.is_confirmed).length;

  useAletheiaScope({
    key: "load/maps",
    label: t("Asking about the field map"),
    suggestions: [t("Which mappings still need a decision?")],
    answer: () => ({ text: t("{n} mappings wait for confirmation.", { n: open }), evidence: maps.filter((m) => !m.is_confirmed).slice(0, 5).map((m) => m.source_field) }),
  });

  const crumbs = useCrumbs();
  return (
    <>
      <PageHeader crumbs={crumbs("load", t("Field and value maps"))} stepper={<Flow label={t("Load journey")} at={2} steps={LOAD_STEPS()} />} back={back} title={t("Field and value maps")} context={t("How source fields and values become target fields and values")} actions={<Button onClick={() => seed.mutate()} disabled={seed.isPending} title={seed.isPending ? t("Working…") : undefined}>{t("Propose from the dictionary")}</Button>} />
      <div className="mx-col">
      <div className="mx-links">
        <Field label={t("Object")}><Select value={mod} onChange={(e) => setPick(e.target.value)} options={(mods.length ? mods : [mod]).map((m) => ({ value: m, label: `${m} ${humanize(m)}` }))} /></Field>
        <Field label={t("Target system")}><Select value={dest} onChange={(e) => setDest(e.target.value)} options={DEST} /></Field>
      </div>
      {maps.length || values.length ? (
        <dl className="mx-tiles">
          <StatTile label={t("Fields mapped")} value={maps.length} note={t("Source fields with a target field")} />
          <StatTile label={t("Fields confirmed")} value={maps.filter((m) => m.is_confirmed).length} bar={maps.length ? (100 * maps.filter((m) => m.is_confirmed).length) / maps.length : 0} barTone="pass" note={t("of {n} fields", { n: String(maps.length) })} />
          <StatTile label={t("Values mapped")} value={values.length} note={t("Source values with a target value")} />
          <StatTile label={t("Values waiting for approval")} value={values.filter((v) => v.status === "proposed").length} note={t("of {n} values", { n: String(values.length) })} />
        </dl>
      ) : null}
      <Card title={t("Maps")}>
        <Tabs idBase="mx-maps" label={t("Map type")} value={tab} onChange={setTab} items={[{ id: "fields", label: t("Field map"), badge: String(maps.length) }, { id: "values", label: t("Value map"), badge: String(values.length) }, { id: "customer", label: t("Customer fields"), badge: String(custom.length) }]} />
        <div id={`mx-maps-panel-${tab}`} role="tabpanel">
          {tab === "customer" ? (
            <Gate loading={cf.isLoading} error={cf.isError} retry={() => void cf.refetch()} what={t("the customer fields")}>
              {custom.length ? (
                <DataTable<CustomerField>
                  label={t("Customer fields")}
                  rows={custom}
                  rowKey={(m) => m.id}
                  columns={[
                    { key: "s", label: t("Standard field"), sort: (m) => m.standard_field, render: (m) => <FieldChip code={m.standard_field} description={m.standard_label ?? undefined} /> },
                    { key: "c", label: t("Customer field"), sort: (m) => m.customer_field ?? "", render: (m) => (m.customer_field ? <FieldChip code={m.customer_field} description={m.customer_label ?? undefined} /> : t("Not mapped")) },
                    { key: "t", label: t("Data type"), render: (m) => m.data_type },
                    { key: "m", label: t("Mapped"), render: (m) => (m.is_mapped ? t("Yes") : t("No")) },
                    { key: "n", label: t("Note"), render: (m) => m.notes ?? "" },
                  ]}
                />
              ) : <EmptyState heading={t("No customer fields for this object")} body={t("Customer field names are kept under Admin, field mappings.")} />}
            </Gate>
          ) : tab === "fields" ? (
            <Gate loading={fm.isLoading} error={fm.isError} retry={() => void fm.refetch()} what={t("the field map")}>
              {maps.length ? (
                <DataTable<FieldMapping>
                  label={t("Field map")}
                  rows={maps}
                  rowKey={(m) => m.id}
                  columns={[
                    { key: "s", label: t("Source field"), sort: (m) => m.source_field, render: (m) => <FieldChip code={m.source_field} description={m.source_def?.description ?? undefined} /> },
                    { key: "d", label: t("Target field"), sort: (m) => m.dest_field ?? "", render: (m) => (m.dest_table && m.dest_field ? <FieldChip code={`${m.dest_table}.${m.dest_field}`} description={m.target_def?.description ?? undefined} /> : t("Not migrated")) },
                    { key: "o", label: t("Origin"), render: (m) => originLabel(m.origin) },
                    { key: "n", label: t("Note"), render: (m) => m.transform_note ?? "" },
                    { key: "c", label: t("Confirmed"), render: (m) => <Toggle hideLabel label={t("Confirmed {f}", { f: m.source_field })} checked={m.is_confirmed} onChange={(on) => confirm.mutate({ id: m.id, on })} /> },
                    { key: "x", label: "", render: (m) => <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Delete mapping {f}", { f: m.source_field }), danger: true, onClick: () => setAsk({ kind: "field", id: m.id, name: m.source_field }) }]} /> },
                  ]}
                />
              ) : <EmptyState heading={t("No mappings yet. Propose them from the dictionary.")} body={t("Use the dictionary to propose the mappings.")} />}
              <div className="mx-links">
                <Input aria-label={t("Source field")} placeholder="MARA.MTART" value={add.source} onChange={(e) => setAdd({ ...add, source: e.target.value })} />
                <Input aria-label={t("Target table")} placeholder="MARA" value={add.table} onChange={(e) => setAdd({ ...add, table: e.target.value })} />
                <Input aria-label={t("Target field")} placeholder="MTART" value={add.field} onChange={(e) => setAdd({ ...add, field: e.target.value })} />
                <Button variant="primary" onClick={() => create.mutate()} disabled={!add.source || !add.table || !add.field || create.isPending} title={create.isPending ? t("Working…") : !add.source || !add.table || !add.field ? t("Pick a source, a table and a field first.") : undefined}>{t("Add mapping")}</Button>
              </div>
            </Gate>
          ) : (
            <Gate loading={vm.isLoading} error={vm.isError} retry={() => void vm.refetch()} what={t("the value map")}>
              <Select aria-label={t("Target field")} value={vf} onChange={(e) => setVf(e.target.value)} options={[...new Set([vf, ...maps.filter((m) => m.value_map && m.dest_table).map((m) => `${m.dest_table}.${m.dest_field}`)])].map((f) => ({ value: f, label: f }))} />
              {values.length ? (
                <DataTable<ValueEntry>
                  label={t("Value map")}
                  rows={values}
                  rowKey={(v) => v.id}
                  columns={[
                    { key: "s", label: t("Source value"), sort: (v) => v.source_value, render: (v) => <code className="mx-code">{v.source_value}</code> },
                    { key: "t", label: t("Target value"), sort: (v) => v.target_value, render: (v) => <code className="mx-code">{v.target_value}</code> },
                    { key: "o", label: t("Origin"), render: (v) => originLabel(v.match_basis ?? "manual") },
                    { key: "n", label: t("Note"), render: (v) => v.note ?? "" },
                    { key: "st", label: t("Status"), render: (v) => (v.status === "proposed" ? t("Proposed") : t("Confirmed")) },
                    { key: "u", label: t("Updated"), sort: (v) => v.updated_at ?? "", render: (v) => when(v.updated_at) },
                    { key: "x", label: "", render: (v) => (
                      <>
                        {v.status === "proposed" ? <Button onClick={() => decide.mutate({ id: v.id, d: "approve" })}>{t("Approve")}</Button> : null}
                        {v.status === "proposed" ? <Button onClick={() => decide.mutate({ id: v.id, d: "reject" })}>{t("Reject")}</Button> : null}
                        <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Delete value {v}", { v: v.source_value }), danger: true, onClick: () => setAsk({ kind: "value", id: v.id, name: v.source_value }) }]} />
                      </>
                    ) },
                  ]}
                />
              ) : <EmptyState heading={t("No value mappings for this field")} body={t("Add a value mapping when the source and target values differ.")} />}
              <div className="mx-links">
                <Input aria-label={t("Source value")} value={vadd.source} onChange={(e) => setVadd({ ...vadd, source: e.target.value })} />
                <Input aria-label={t("Target value")} value={vadd.target} onChange={(e) => setVadd({ ...vadd, target: e.target.value })} />
                <Input aria-label={t("Note")} value={vadd.note} onChange={(e) => setVadd({ ...vadd, note: e.target.value })} />
                <Button variant="primary" onClick={() => addV.mutate()} disabled={!vadd.source || !vadd.target || addV.isPending} title={addV.isPending ? t("Working…") : !vadd.source || !vadd.target ? t("Enter a source and a target value first.") : undefined}>{t("Add value mapping")}</Button>
              </div>
            </Gate>
          )}
        </div>
      </Card>
      </div>
      <Confirm danger open={!!ask} title={ask?.kind === "field" ? t("Delete this field mapping?") : t("Delete this value mapping?")} confirmLabel={t("Delete")} cancelLabel={t("Cancel")} onCancel={() => setAsk(null)} onConfirm={remove}>
        {t("{name} is removed for everyone. This cannot be undone.", { name: ask?.name ?? "" })}
      </Confirm>
    </>
  );
}
