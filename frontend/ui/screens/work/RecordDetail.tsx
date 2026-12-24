"use client";

import { useState } from "react";
import { postDecide } from "@/lib/api/v2/work";
import { formatModuleName } from "@/lib/format";
import { useWorkRecord } from "@/lib/v2/work-queries";
import { STATUS_LABEL } from "@/lib/v2/work";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { Button, Confirm, DetailPanel, useSheet, EmptyState, ErrorState, FieldChip, Field, Input, Skeleton, StatTile } from "@/ui/kit";
import { Comments } from "./Comments";
import { DecisionTrail, ReviewBanner } from "./DecisionTrail";
import { sevLabel, sevOf, fieldText, day, suggestedHint, useDo } from "./shared";
import { UndoBar } from "./UndoBar";
import { OpenDocumentsChip } from "./OpenDocuments";

/** One record's decide panel: Overview, Fix and Why. Used beside the list and inside the record sheet. */
export function RecordDetail({ module, recordKey, version }: { module: string; recordKey: string; version?: string }) {
  const [tab, setTab] = useState("overview");
  const [undo, setUndo] = useState<{ id: string; msg: string } | null>(null);
  const [val, setVal] = useState<Record<string, string>>({});
  // "Not an issue" signs the finding off, and a sign-off needs a reason (the API refuses one without)
  const [ask, setAsk] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const run = useDo();
  const sheets = useSheet();
  const rec = useWorkRecord(module, recordKey, version);
  if (rec.isLoading) return <Skeleton lines={5} label={t("Loading the record")} />;
  if (rec.isError || !rec.data) return <ErrorState heading={t("The record could not be loaded")} retryLabel={t("Try again")} onRetry={() => void rec.refetch()} />;
  const d = rec.data;
  const top = d.issues[0];
  const decide = async (check: string, action: "accept" | "edit" | "not_an_issue", value?: string, why?: string) => {
    const r = await run(() => postDecide([{ module, record_key: recordKey, check_id: check, action, value, note: why }], version), () => t("Your decision is saved."));
    if (r?.action_id) setUndo({ id: r.action_id, msg: t("Your decision is saved.") });
  };
  const signOff = () => {
    const check = ask;
    if (!check || !note.trim()) return;
    setAsk(null);
    void decide(check, "not_an_issue", undefined, note.trim());
  };
  return (
    <>
      <Confirm open={ask !== null} title={t("Mark this finding as not an issue?")} confirmLabel={t("Not an issue")} cancelLabel={t("Cancel")}
        onCancel={() => setAsk(null)} onConfirm={signOff}>
        <Field label={t("Reason")}><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {note.trim() ? null : <p role="status" className="mx-muted">{t("Give a reason.")}</p>}
      </Confirm>
      <ReviewBanner module={module} recordKey={recordKey} />
      <DetailPanel idBase="mx-work" label={t("Record detail")} tabsLabel={t("Record detail views")}
        header={<>
          <span className="mx-sev" data-sev={sevOf(top?.severity ?? "info")}><i className="mx-dot" aria-hidden="true" />{sevLabel(top?.severity ?? "info")}</span>
          <h2 className="mx-card-t"><code className="mx-code">{recordKey}</code> {d.name}</h2>
        </>}
        tabs={[{ id: "overview", label: t("Overview") }, { id: "fix", label: t("Fix"), badge: String(d.issues.length) }, { id: "why", label: t("Why") }]}
        value={tab} onChange={setTab}>
        {tab === "overview" ? (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Status")} value={STATUS_LABEL[d.status] ?? d.status} note={t("Current state of this record")} />
              <StatTile label={t("Open issues")} value={d.issues.length} note={t("Rule findings still open on this record")} />
              <StatTile label={t("Owner")} value={d.assignee_email ?? t("Not assigned")} note={t("Person who fixes this record")} />
            </dl>
            <p className="mx-cap">{t("Object")} <FieldChip code={module} description={formatModuleName(module)} /> <OpenDocumentsChip module={module} recordKey={recordKey} /></p>
            {d.events.length ? (
              <ul className="mx-list" aria-label={t("History")}>
                {d.events.map((e, i) => <li key={i}>{day(e.created_at)} {e.user_label ?? ""} {labelText(e.action)}{e.to_value ? ` ${e.to_value}` : ""}</li>)}
              </ul>
            ) : null}
            <DecisionTrail module={module} recordKey={recordKey} />
            <Button title={t("See every decision made on this record")} onClick={() => sheets.open("decisions", { module, recordKey })}>{t("Decisions")}</Button>
            <Comments kind="record" id={`${module}|${recordKey}`} />
          </>
        ) : tab === "fix" ? (
          !d.issues.length ? <EmptyState heading={t("Nothing to fix here")} body={t("This record passes every rule. Pick another record from the list.")} /> : (
            <>
            <section className="mx-section" aria-label={t("Record context")}>
              <p className="mx-cap">{t("Record context")}</p>
              <p>{t("Country")}: {d.country ?? t("Country not known from the record")}</p>
              {d.context?.length ? (
                <ul className="mx-list">
                  {d.context.map((c) => <li key={c.field}><FieldChip code={c.field} description={fieldText(c.field, c.label)} /> {c.value}</li>)}
                </ul>
              ) : null}
            </section>
            <ul className="mx-list" aria-label={t("Issues")}>
              {d.issues.map((i) => (
                <li key={i.check_id} className="mx-section">
                  <p>{i.field ? <FieldChip code={i.field} description={fieldText(i.field, d.field_descriptions?.[i.field])} /> : null} {i.message}</p>
                  <p className="mx-muted">{t("Now")}: {i.current_value ?? t("empty")} {i.suggestion ? `${t("Proposed")}: ${i.suggestion.value}` : ""}</p>
                  {i.instruction ? <p>{t("How to fix")}: {i.instruction}</p> : null}
                  {i.suggestion?.why ? <p className="mx-muted">{t("Basis")}: {i.suggestion.why}{i.suggestion.confidence ? ` (${t("Confidence")}: ${i.suggestion.confidence})` : ""}</p> : null}
                  {i.allowed_values?.length ? <p className="mx-muted">{t("Allowed values")}: {i.allowed_values.slice(0, 12).map((a) => a.label ? `${a.value} ${a.label}` : a.value).join(", ")}</p> : null}
                  {(() => {
                    const sug = i.suggestion?.value ?? "";
                    const v = val[i.check_id] ?? sug;
                    const same = !!sug && v === sug;
                    const empty = !v.trim();
                    const why = !d.can.fix ? t("Your role cannot fix records.") : empty ? t("Type a value to save it.") : undefined;
                    return (
                      <>
                        <Field label={t("New value")} hint={suggestedHint(i.suggestion)}>
                          <Input value={v} placeholder={sug ? undefined : t("Type the correct value")} onChange={(e) => setVal({ ...val, [i.check_id]: e.target.value })} />
                        </Field>
                        <div className="mx-links">
                          <Button variant="primary" disabled={!d.can.fix || empty} data-testid="fix-primary"
                            title={why ?? (same ? t("Use Meridian's suggested value for this field") : t("Save the value you typed for this field"))}
                            onClick={() => void (same ? decide(i.check_id, "accept") : decide(i.check_id, "edit", v))}>
                            {same ? t("Accept suggestion") : t("Save value")}
                          </Button>
                          {sug && !same ? (
                            <Button variant="ghost" title={t("Put Meridian's suggested value back in the box")} onClick={() => setVal({ ...val, [i.check_id]: sug })}>{t("Reset to suggestion")}</Button>
                          ) : null}
                          <Button disabled={!d.can.fix} title={d.can.fix ? t("The current value is right; close this finding without a change") : t("Your role cannot fix records.")}
                            onClick={() => { setNote(""); setAsk(i.check_id); }}>{t("Not an issue")}</Button>
                        </div>
                        {why ? <p role="status" className="mx-muted">{why}</p> : null}
                      </>
                    );
                  })()}
                </li>
              ))}
            </ul>
            </>
          )
        ) : (
          <ul className="mx-list" aria-label={t("Why it matters")}>
            {d.issues.map((i) => (
              <li key={i.check_id} className="mx-section">
                {i.field ? <p><FieldChip code={i.field} description={fieldText(i.field, d.field_descriptions?.[i.field])} /></p> : null}
                <p>{i.why_it_matters}</p>
                {i.sap_impact ? <p className="mx-muted">{t("SAP impact")}: {i.sap_impact}</p> : null}
                {i.instruction ? <p className="mx-muted">{i.instruction}</p> : null}
              </li>
            ))}
            {!d.issues.length ? <EmptyState heading={t("No open issue on this record")} body={t("This record passes every rule. Pick another record from the list.")} /> : null}
          </ul>
        )}
      </DetailPanel>
      <UndoBar message={undo?.msg ?? ""} actionId={undo?.id ?? null} onDone={() => setUndo(null)} />
    </>
  );
}
