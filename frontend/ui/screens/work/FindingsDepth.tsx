"use client";

/** Findings depth (design D): failing rows by country per rule, and the diff, send back and reassign actions of a batch package. */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getBatch, reassignBatch } from "@/lib/api/v2/batches";
import { getByCountry } from "@/lib/api/v2/depth-d";
import { getStewardTeam } from "@/lib/api/v2/steward-queue";
import { postSendBack } from "@/lib/api/v2/work";
import { roleReason, useCan } from "@/lib/permissions";
import { countryLabel } from "@/lib/v2/country";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Button, Card, Confirm, DataTable, EmptyState, Field, FieldChip, Select, Textarea, useToast } from "@/ui/kit";
import { Gate, refreshV2, useQ } from "../people/common";

/** One bar per country for the rules with the most failing rows. A record with no country of its own counts as Unknown. */
export function ByCountryCard({ module }: { module?: string }) {
  const q = useQ(["findings-by-country", module ?? ""], () => getByCountry(module));
  const ruleText = useRuleText();
  return (
    <Card title={t("Failing rows by country")} sub={t("Each record's own country. A record with none is counted as unknown, never guessed.")}>
      <Gate q={q} label={t("Loading the countries")}>
        {(d) => {
          const rules = Object.entries(d.rules).sort((a, b) => b[1].total - a[1].total).slice(0, 5);
          if (rules.length === 0) return <EmptyState heading={t("No failing rows")} body={t("No run has failing rows to split by country yet.")} />;
          return (
            <ul className="mx-qage" aria-label={t("Failing rows by country")}>
              {rules.map(([rule, r]) => (
                <li key={rule}>
                  <FieldChip code={rule} description={ruleText(rule)} />
                  <span className="mx-chips">
                    {r.countries.map((c) => <span key={c.country} className="mx-muted" title={t("{n} failing rows in {c}", { n: whole(c.rows), c: countryLabel(c.country) })}>{`${countryLabel(c.country)} ${whole(c.rows)}`}</span>)}
                    {r.unknown > 0 ? <span className="mx-muted" title={t("These records carry no country")}>{`${t("Unknown")} ${whole(r.unknown)}`}</span> : null}
                  </span>
                  <span className="mx-num">{whole(r.total)}</span>
                </li>
              ))}
            </ul>
          );
        }}
      </Gate>
    </Card>
  );
}

type Dlg = { kind: "diff" | "back" | "reassign"; id: string; name: string } | null;

/** See the diff, Send back and Reassign for one batch package. */
export function PackageActions({ id, name, status }: { id: string; name: string; status: string }) {
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const [dlg, setDlg] = useState<Dlg>(null);
  const [note, setNote] = useState("");
  const [to, setTo] = useState("");
  const detail = useQ(["batch-diff", dlg?.id ?? ""], () => getBatch(dlg?.id ?? ""), dlg?.kind === "diff");
  const people = useQ(["batch-people"], getStewardTeam, dlg?.kind === "reassign");
  const ok = (m: string) => { setDlg(null); setNote(""); setTo(""); toast(m, "good"); void refreshV2(qc); };
  const bad = () => toast(t("The change was not saved."), "bad");
  const back = useMutation({ mutationFn: () => postSendBack(id, note.trim()), onSuccess: () => ok(t("Sent back to the stewards")), onError: bad });
  const move = useMutation({ mutationFn: () => reassignBatch(id, to), onSuccess: (r) => ok(t("{n} fixes reassigned", { n: r.reassigned })), onError: bad });
  const open = (kind: "diff" | "back" | "reassign") => setDlg({ kind, id, name });
  return (
    <>
      <Button variant="ghost" title={t("See every value this batch changes, before and after")} onClick={() => open("diff")}>{t("See the diff")}</Button>
      <Button variant="ghost" disabled={status !== "draft" || !can("approve")} title={!can("approve") ? roleReason("approve") : status !== "draft" ? t("Only a draft batch can be sent back") : t("Return this batch to the stewards with a note")} onClick={() => open("back")}>{t("Send back")}</Button>
      <Button variant="ghost" disabled={!can("assign")} title={can("assign") ? t("Give every open fix of this batch to one person") : roleReason("assign")} onClick={() => open("reassign")}>{t("Reassign")}</Button>
      <Confirm open={dlg?.kind === "diff"} title={t("What {name} changes", { name })} confirmLabel={t("Close")} cancelLabel={t("Cancel")} onCancel={() => setDlg(null)} onConfirm={() => setDlg(null)}>
        <Gate q={detail} label={t("Loading the diff")}>
          {(d) => d.items.length === 0 ? <EmptyState heading={t("Nothing to change")} body={t("This batch holds no fixes.")} /> : (
            <DataTable<(typeof d.items)[number]> label={t("Before and after")} rows={d.items} rowKey={(i) => i.id} height={280}
              columns={[
                { key: "rec", label: t("Record"), render: (i) => i.record_key },
                { key: "f", label: t("Field"), render: (i) => (i.field ? <FieldChip code={i.field} description={i.check_id} /> : "") },
                { key: "was", label: t("Before"), render: (i) => i.current_value || t("Blank") },
                { key: "now", label: t("After"), render: (i) => i.proposed_value ?? t("n/a") },
              ]} />
          )}
        </Gate>
      </Confirm>
      <Confirm open={dlg?.kind === "back"} title={t("Send {name} back?", { name })} confirmLabel={t("Send back")} cancelLabel={t("Cancel")} onCancel={() => setDlg(null)} onConfirm={() => note.trim() && back.mutate()}>
        <Field label={t("Why it goes back")}><Textarea value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </Confirm>
      <Confirm open={dlg?.kind === "reassign"} title={t("Reassign {name}", { name })} confirmLabel={t("Reassign")} cancelLabel={t("Cancel")} onCancel={() => setDlg(null)} onConfirm={() => to && move.mutate()}>
        <Field label={t("Assign to")}>
          <Select value={to} onChange={(e) => setTo(e.target.value)} options={[{ value: "", label: t("Choose a person") }, ...(people.data?.members ?? []).map((u) => ({ value: u.id, label: u.name ?? u.email ?? u.id }))]} />
        </Field>
      </Confirm>
    </>
  );
}
