"use client";

import { useState } from "react";
import { apiDetail, usePolicy, useSavePolicy, type MoveDecision, type MovePolicy } from "@/lib/api/next/move";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Chip, Field, FieldChip, Input, Toggle } from "@/ui/kit";
import { Gate } from "../common";

const list = (s: string) => s.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean);

/** A comma-separated list: the text stays as typed, the list goes up on every change. */
function ListInput({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const [text, setText] = useState(value.join(", "));
  return <Input value={text} onChange={(e) => { setText(e.target.value); onChange(list(e.target.value)); }} />;
}

/** The move defaults a project can apply; none applies unless the project turns it on. */
const decisions = (): { code: MoveDecision; label: string }[] => [
  { code: "D1", label: t("User accounts: leave out accounts with no employment, add inactive accounts for people who left") },
  { code: "D2", label: t("Duplicate addresses: keep the latest of each person, type and start date") },
  { code: "D3", label: t("Manager checks: list managers who left, are missing or have no job on the date") },
  { code: "D5", label: t("Pay scale check: list pay scale codes the source pay scale objects lack") },
];

/** The project's policy: its decisions, stored per project, copied into each plan when the plan is made. */
export function Policy({ project }: { project: string }) {
  const q = usePolicy(project);
  const save = useSavePolicy(project);
  const [draft, setDraft] = useState<MovePolicy | null>(null);
  const p = draft ?? q.data?.policy ?? null;  // the edits, over the stored policy
  const set = (k: keyof MovePolicy, v: MovePolicy[keyof MovePolicy]) => p && setDraft({ ...p, [k]: v });
  const flip = <T,>(xs: T[], x: T) => (xs.includes(x) ? xs.filter((y) => y !== x) : [...xs, x]);

  return (
    <Card title={t("Project policy")} sub={t("This project's decisions. Each plan keeps the policy it was made with.")}>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the project policy")}>
        {p && q.data ? (
          <div className="mx-col">
            {!q.data.stored ? <p className="mx-muted" role="status">{t("Nothing saved for this project yet. SAP standard applies: every country loads, no target value is replaced, no row is changed.")}</p> : null}
            <Field label={t("Excluded countries")} hint={t("Country codes, separated by commas. People here are never loaded.")}>
              <ListInput value={p.exclude_countries} onChange={(v) => set("exclude_countries", v)} />
            </Field>
            <Field label={t("Active status codes")} hint={t("Employment status codes a pilot sample counts as active. A pilot needs them.")}>
              <ListInput value={p.active_status} onChange={(v) => set("active_status", v)} />
            </Field>
            <Field label={t("Not in the source")} hint={t("Entities the source has no set for. Their tables are listed, not loaded.")}>
              <ListInput value={p.not_in_source} onChange={(v) => set("not_in_source", v)} />
            </Field>
            <div role="group" aria-label={t("Move defaults")} className="mx-col">
              {decisions().map((d) => <Toggle key={d.code} label={`${d.code}: ${d.label}`} checked={p.decisions.includes(d.code)} onChange={() => set("decisions", flip(p.decisions, d.code))} />)}
            </div>
            <div role="group" aria-label={t("Security and licensed modules")} className="mx-col">
              <Toggle label={t("Move security data: permission groups and role assignments")} checked={p.move_security} onChange={(v) => set("move_security", v)} />
              <p className="mx-muted">{p.move_security
                ? t("On. Permission groups load in their own last wave, each with its listed members only; role assignments go to the archive file. Check every group and member before the live run.")
                : t("Off, the default. Permission groups and role assignments are left out of every plan of this project.")}</p>
              <Toggle label={t("SuccessFactors Learning is licensed")} checked={p.learning_licensed} onChange={(v) => set("learning_licensed", v)} />
            </div>
            <p className="mx-muted">{t("Stages where the source replaces values the target already holds. None chosen: the target keeps its values.")}</p>
            <div role="group" aria-label={t("Source wins in these stages")} className="mx-actions">
              {q.data.stages.map((s) => <Chip key={s} selected={p.source_wins_stages.includes(s)} onClick={() => set("source_wins_stages", flip(p.source_wins_stages, s))}>{s}</Chip>)}
            </div>
            <p><FieldChip code={String(Object.keys(p.first_record).length)} description={t("picklists with allowed first-record values")} /></p>
            {save.isError ? <p className="mx-field-e" role="alert">{apiDetail(save.error) ?? t("The policy could not be saved.")}</p> : null}
            {save.isSuccess ? <p className="mx-muted" role="status">{t("Saved. New plans take this policy.")}</p> : null}
            <div className="mx-actions">
              <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate(p)}>{save.isPending ? t("Saving") : t("Save the policy")}</Button>
            </div>
          </div>
        ) : null}
      </Gate>
    </Card>
  );
}
