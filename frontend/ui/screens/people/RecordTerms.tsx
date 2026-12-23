"use client";

import "@/ui/screens/rules/w5.css";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { validateRecordContract, type ValidateResult } from "@/lib/api/v2/record-contracts";
import { updateContract, type Contract } from "@/lib/api/v2/roles";
import { roleReason, useCan } from "@/lib/permissions";
import { useLandscape } from "@/lib/v2/queries";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Field, Input, Select, Toggle, useToast } from "@/ui/kit";
import { refreshV2 } from "./common";

type Kind = "rule" | "mandatory" | "allowed_values" | "format";
interface Clause { id: string; kind: Kind; rule: string; field: string; text: string }
interface Raw { id?: string; rule?: string; field?: string; mandatory?: boolean; allowed_values?: string[]; format?: string }

const kindText = (k: Kind) => (k === "rule" ? t("An existing rule") : k === "mandatory" ? t("Field must be filled") : k === "allowed_values" ? t("Field must be one of") : t("Field must match a format"));
const fromRaw = (c: Raw, i: number): Clause => ({ id: c.id ?? `c${i + 1}`, kind: c.rule ? "rule" : c.allowed_values ? "allowed_values" : c.format ? "format" : "mandatory", rule: c.rule ?? "", field: c.field ?? "", text: c.allowed_values?.join(", ") ?? c.format ?? "" });
const toRaw = (c: Clause): Raw => (c.kind === "rule" ? { id: c.id, rule: c.rule.trim() } : c.kind === "mandatory" ? { id: c.id, field: c.field.trim(), mandatory: true } : c.kind === "allowed_values" ? { id: c.id, field: c.field.trim(), allowed_values: c.text.split(",").map((x) => x.trim()).filter(Boolean) } : { id: c.id, field: c.field.trim(), format: c.text });

/** The rules judged on each changed record of a contract's object, the limits on the change itself, and whether the schema may change. */
export function RecordTerms({ c }: { c: Contract }) {
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const land = useLandscape(null);
  const rc = (c.record_contract ?? {}) as { module?: string; clauses?: Raw[]; stream?: { max_changed_pct?: number | null; max_deleted?: number | null }; schema?: { frozen?: boolean } };
  const [clauses, setClauses] = useState<Clause[]>((rc.clauses ?? []).map(fromRaw));
  const [pct, setPct] = useState(rc.stream?.max_changed_pct == null ? "" : String(rc.stream.max_changed_pct));
  const [del, setDel] = useState(rc.stream?.max_deleted == null ? "" : String(rc.stream.max_deleted));
  const [frozen, setFrozen] = useState(!!rc.schema?.frozen);
  const [res, setRes] = useState<ValidateResult | null>(null);
  const obj = rc.module ?? (c.quality_contract as { module?: string } | null)?.module ?? c.producer;
  const body = () => ({ ...rc, module: obj, clauses: clauses.map(toRaw), stream: { max_changed: null, max_changed_pct: pct.trim() ? Number(pct) : null, max_deleted: del.trim() ? Number(del) : null }, schema: { frozen } });
  const set = (i: number, p: Partial<Clause>) => { setClauses((x) => x.map((y, j) => (j === i ? { ...y, ...p } : y))); setRes(null); };
  const check = useMutation({ mutationFn: () => validateRecordContract(body(), land.data?.systems[0]?.id ?? null), onSuccess: setRes, onError: (e) => toast(errorSentence(e, t("The rules could not be checked.")), "bad") });
  const save = useMutation({ mutationFn: () => updateContract(c.id, { record_contract: body() }), onSuccess: () => { toast(t("Contract saved"), "good"); void refreshV2(qc); }, onError: (e) => toast(errorSentence(e, t("The contract could not be saved")), "bad") });
  const allowed = can("manage_rules");
  const bad = (pct.trim() && !(Number(pct) >= 0 && Number(pct) <= 100)) || (del.trim() && !(Number.isInteger(Number(del)) && Number(del) >= 0));
  return (
    <Card title={t("Rules for each changed record")} sub={t("Each delta extraction is checked against these rules.")}>
      <div className="mx-col">
        {clauses.map((x, i) => {
          const shown = res?.clauses.find((r) => r.id === x.id);
          return (
            <div key={x.id} className="w5-item">
              <Field label={t("Kind of rule")}><Select value={x.kind} onChange={(e) => set(i, { kind: e.target.value as Kind })} options={(["rule", "mandatory", "allowed_values", "format"] as Kind[]).map((k) => ({ value: k, label: kindText(k) }))} /></Field>
              {x.kind === "rule" ? <Field label={t("Rule id")} hint={t("A shipped or your own rule, such as MM013")}><Input value={x.rule} onChange={(e) => set(i, { rule: e.target.value })} /></Field> : <Field label={t("Field")} hint={t("TABLE.FIELD, such as MARA.MATKL")}><Input value={x.field} onChange={(e) => set(i, { field: e.target.value })} /></Field>}
              {x.kind === "allowed_values" || x.kind === "format" ? <Field label={x.kind === "format" ? t("Format") : t("Allowed values")} hint={x.kind === "format" ? t("A pattern, such as ^[A-Z0-9]+$") : t("Separate the values with commas")}><Input value={x.text} onChange={(e) => set(i, { text: e.target.value })} /></Field> : null}
              {shown ? <p role="status">{shown.reading}</p> : null}
              <Button variant="ghost" onClick={() => { setClauses((l) => l.filter((_, j) => j !== i)); setRes(null); }}>{t("Remove the rule")}</Button>
            </div>
          );
        })}
        {res?.errors.map((e) => <p key={e} role="alert">{e}</p>)}
        <Button variant="secondary" onClick={() => setClauses((l) => [...l, { id: `c${l.length + 1}`, kind: "mandatory", rule: "", field: "", text: "" }])}>{t("Add a rule")}</Button>
        <Field label={t("Most changed records, in percent")} hint={t("Optional. Limits the size of one delta.")}><Input value={pct} inputMode="decimal" onChange={(e) => setPct(e.target.value)} /></Field>
        <Field label={t("Most deleted records")} hint={t("Optional. Zero allows none.")}><Input value={del} inputMode="numeric" onChange={(e) => setDel(e.target.value)} /></Field>
        <Toggle label={t("Schema must not change")} checked={frozen} onChange={setFrozen} />
        {bad ? <p role="alert">{t("Percent is from 0 to 100 and deleted records a whole number from 0.")}</p> : null}
        <div className="mx-head-actions">
          <Button variant="secondary" disabled={!allowed || check.isPending || !clauses.length} title={allowed ? undefined : roleReason("manage_rules")} onClick={() => check.mutate()}>{t("Check the rules")}</Button>
          <Button variant="primary" disabled={!allowed || save.isPending || !!bad} title={allowed ? undefined : roleReason("manage_rules")} onClick={() => save.mutate()}>{t("Save the rules")}</Button>
        </div>
      </div>
    </Card>
  );
}
