"use client";

/**
 * The second view of the glossary: the governed words of material descriptions, the description standards (templates) and
 * the unit words. A proposed word or standard changes nothing until a second person approves it. Proposals about records
 * themselves are cleaning queue rows and show in /work/clean.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { decideTerms, getTemplates, getTerms, getUnits, proposeTerm, transitionTemplate, type Template, type TemplateState, type Term, type TermKind, type TermStatus } from "@/lib/api/v2/normalisation";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, Chip, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, Select, Skeleton, useSheet, useToast } from "@/ui/kit";
import { useQ } from "../../people/common";
import { useSystemPick } from "./shared";

const KINDS: TermKind[] = ["synonym", "abbreviation", "noun", "unit", "stopword"];
const STATUSES: TermStatus[] = ["proposed", "active", "rejected", "retired"];
export const kindWords = (k: TermKind): string => (k === "synonym" ? t("Synonym") : k === "abbreviation" ? t("Abbreviation") : k === "noun" ? t("Noun") : k === "unit" ? t("Unit") : t("Filler word"));
const statusWords = (s: TermStatus): string => (s === "proposed" ? t("Proposed") : s === "active" ? t("In use") : s === "rejected" ? t("Rejected") : t("Retired"));
const originWords = (x: Term): string => (x.origin === "seed" ? t("Built in") : x.origin === "steward" ? t("Added by {name}", { name: x.proposed_by_label ?? t("a steward") }) : t("Learned from steward decisions"));
const templateWords = (s: TemplateState): string => (s === "draft" ? t("Draft") : s === "in_review" ? t("In review") : s === "active" ? t("In use") : t("Retired"));

function useTermDecide() {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: (v: { ids: string[]; decision: "activate" | "reject" | "retire" }) => decideTerms(v.ids, v.decision),
    onSuccess: (r) => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(r.skipped.length ? t("{n} updated, {m} skipped. Two phrases are proposed for one word, or it is your own proposal.", { n: r.updated, m: r.skipped.length }) : t("{n, plural, one {# word updated} other {# words updated}}", { n: r.updated }), r.updated ? "good" : "info"); },
    onError: (e) => toast(errorSentence(e, t("The change was not saved.")), "bad"),
  });
}

function TermTable({ rows }: { rows: Term[] }) {
  const can = useCan();
  const decide = useTermDecide();
  const gate = can("approve") ? undefined : roleReason("approve");
  return (
    <DataTable<Term> label={t("Words")} rows={rows} rowKey={(x) => x.id} height={380}
      columns={[
        { key: "v", label: t("Word as written"), sort: (x) => x.term, render: (x) => <span className="mx-chips"><code className="mx-code">{x.term}</code>{x.conflict ? <Badge tone="watch">{t("Two phrases proposed")}</Badge> : null}</span> },
        { key: "p", label: t("Governed phrase"), sort: (x) => x.preferred ?? "", render: (x) => (x.preferred ? <code className="mx-code">{x.preferred}</code> : "") },
        { key: "k", label: t("Kind"), sort: (x) => x.kind, render: (x) => kindWords(x.kind) },
        { key: "l", label: t("Language"), render: (x) => x.language },
        { key: "m", label: t("Material type"), render: (x) => (x.material_type ? <FieldChip code={x.material_type} description="" /> : t("All types")) },
        { key: "e", label: t("Evidence"), render: (x) => t("{support} for, {against} against", { support: x.support, against: x.against }) },
        { key: "i", label: t("Effect"), align: "end", sort: (x) => x.impact_n ?? -1, render: (x) => (x.impact_n == null ? "" : t("Would change {n} descriptions", { n: whole(x.impact_n) })) },
        { key: "o", label: t("Origin"), render: originWords },
        { key: "s", label: t("Status"), render: (x) => <Badge tone={x.status === "active" ? "go" : x.status === "proposed" ? "watch" : "neutral"}>{statusWords(x.status)}</Badge> },
        { key: "a", label: "", render: (x) => (
          <span className="mx-chips">
            {x.status === "proposed" ? <Button variant="secondary" disabled={!can("approve") || decide.isPending} title={gate} onClick={() => decide.mutate({ ids: [x.id], decision: "activate" })}>{t("Use this word")}</Button> : null}
            {x.status === "proposed" ? <Button variant="ghost" disabled={!can("approve") || decide.isPending} title={gate} onClick={() => decide.mutate({ ids: [x.id], decision: "reject" })}>{t("Reject")}</Button> : null}
            {x.status === "active" && x.origin !== "seed" ? <Button variant="ghost" disabled={!can("approve") || decide.isPending} title={gate} onClick={() => decide.mutate({ ids: [x.id], decision: "retire" })}>{t("Retire")}</Button> : null}
          </span>
        ) },
      ]} />
  );
}

/** Description words: synonyms, abbreviations, nouns and filler words, with the proposed ones first. */
export function WordsView() {
  const can = useCan();
  const sheet = useSheet();
  const [status, setStatus] = useState<TermStatus | null>(null);
  const [kind, setKind] = useState<TermKind | null>(null);
  const q = useQ(["norm-terms", status ?? "", kind ?? ""], () => getTerms({ status: status ?? undefined, kind: kind ?? undefined, limit: 500 }));
  return (
    <Card title={t("Description words")} sub={q.data ? t("{n} proposed", { n: q.data.proposed }) : undefined}
      action={<Button variant="secondary" disabled={!can("analyse")} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => sheet.open("term-word", { kind: "synonym" })}>{t("Add a word")}</Button>}>
      <div className="mx-chips">
        {STATUSES.map((s) => <Chip key={s} selected={status === s} onClick={() => setStatus(status === s ? null : s)} count={s === "proposed" ? q.data?.proposed : undefined}>{statusWords(s)}</Chip>)}
        {KINDS.filter((k) => k !== "unit").map((k) => <Chip key={k} selected={kind === k} onClick={() => setKind(kind === k ? null : k)}>{kindWords(k)}</Chip>)}
      </div>
      {q.isPending ? <Skeleton lines={6} label={t("Loading the word list")} />
        : q.isError || !q.data ? <ErrorState heading={t("The word list could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : q.data.items.length === 0 ? <EmptyState heading={t("No word proposed")} body={t("Words appear here when stewards correct descriptions the same way several times.")} />
        : <TermTable rows={[...q.data.items].sort((a, b) => Number(b.status === "proposed") - Number(a.status === "proposed"))} />}
    </Card>
  );
}

/** Description standards: one pattern per material type, with the lifecycle the rule versions have. */
export function StandardsView() {
  const can = useCan();
  const sheet = useSheet();
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQ(["norm-templates"], () => getTemplates());
  const move = useMutation({
    mutationFn: (v: { id: string; to: "in_review" | "active" | "retired" }) => transitionTemplate(v.id, v.to),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The standard was updated."), "good"); },
    onError: (e) => toast(errorSentence(e, t("The change was not saved. The author of a standard cannot approve it.")), "bad"),
  });
  return (
    <Card title={t("Description standards")}
      action={<Button variant="secondary" disabled={!can("manage_rules")} title={can("manage_rules") ? undefined : roleReason("manage_rules")} onClick={() => sheet.open("description-template", null)}>{t("New standard")}</Button>}>
      {q.isPending ? <Skeleton lines={4} label={t("Loading the standards")} />
        : q.isError || !q.data ? <ErrorState heading={t("The standards could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : q.data.items.length === 0 ? <EmptyState heading={t("No description standard yet")} body={t("A standard says which parts a description has, in which order, for one material type.")} />
        : (
          <DataTable<Template> label={t("Description standards")} rows={q.data.items} rowKey={(x) => x.id} height={320}
            columns={[
              { key: "n", label: t("Name"), sort: (x) => x.name, render: (x) => x.name },
              { key: "m", label: t("Material type"), render: (x) => (x.material_type ? <FieldChip code={x.material_type} description="" /> : t("All types")) },
              { key: "g", label: t("Group"), render: (x) => x.material_group ?? "" },
              { key: "l", label: t("Language"), render: (x) => x.language },
              { key: "v", label: t("Version"), align: "end", render: (x) => x.version },
              { key: "s", label: t("State"), render: (x) => <Badge tone={x.state === "active" ? "go" : x.state === "in_review" ? "watch" : "neutral"}>{templateWords(x.state)}</Badge> },
              { key: "a", label: "", render: (x) => (
                <span className="mx-chips">
                  <Button variant="ghost" disabled={!can("manage_rules")} title={can("manage_rules") ? undefined : roleReason("manage_rules")} onClick={() => sheet.open("description-template", x)}>{x.state === "draft" ? t("Edit") : t("New version")}</Button>
                  {x.state === "draft" ? <Button variant="secondary" disabled={!can("manage_rules") || move.isPending} title={can("manage_rules") ? undefined : roleReason("manage_rules")} onClick={() => move.mutate({ id: x.id, to: "in_review" })}>{t("Send for review")}</Button> : null}
                  {x.state === "in_review" ? <Button variant="secondary" disabled={!can("approve") || move.isPending} title={can("approve") ? t("Not the author") : roleReason("approve")} onClick={() => move.mutate({ id: x.id, to: "active" })}>{t("Approve")}</Button> : null}
                  {x.state === "active" ? <Button variant="ghost" disabled={!can("manage_rules") || move.isPending} title={can("manage_rules") ? undefined : roleReason("manage_rules")} onClick={() => move.mutate({ id: x.id, to: "retired" })}>{t("Retire")}</Button> : null}
                </span>
              ) },
            ]} />
        )}
    </Card>
  );
}

/** Units of measure: where the unit list comes from, and the words this tenant added. */
export function UnitsView() {
  const can = useCan();
  const sheet = useSheet();
  const pick = useSystemPick();
  const q = useQ(["norm-units", pick.id], () => getUnits(pick.id || undefined), !pick.loading);
  return (
    <Card title={t("Units")} action={<Button variant="secondary" disabled={!can("analyse")} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => sheet.open("term-word", { kind: "unit", units: (q.data?.units ?? []).map((u) => u.code) })}>{t("Add a word")}</Button>}>
      {pick.control}
      {q.isPending || pick.loading ? <Skeleton lines={4} label={t("Loading the units")} />
        : q.isError || !q.data ? <ErrorState heading={t("The units could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : (
          <div className="mx-col">
            <p>{q.data.source === "system" ? t("Units are read from this system's own unit tables") : t("This system's unit tables were not read. The built-in list is used.")}</p>
            {q.data.synonyms.length === 0 ? <EmptyState heading={t("No extra unit word")} /> : <TermTable rows={q.data.synonyms} />}
          </div>
        )}
    </Card>
  );
}

/** Add a word. The unit kind takes the system's own unit codes only. */
export function TermWordSheet({ arg }: { arg?: { kind?: TermKind; units?: string[] } | null }) {
  const sheet = useSheet();
  const toast = useToast();
  const qc = useQueryClient();
  const can = useCan();
  const [kind, setKind] = useState<TermKind>(arg?.kind ?? "synonym");
  const [term, setTerm] = useState("");
  const [preferred, setPreferred] = useState("");
  const [language, setLanguage] = useState("E");
  const [mt, setMt] = useState("");
  const needsPreferred = kind === "synonym" || kind === "abbreviation" || kind === "unit";
  const unitBad = kind === "unit" && !!arg?.units?.length && !arg.units.includes(preferred.trim());
  const bad = !term.trim() || (needsPreferred && !preferred.trim()) || unitBad;
  const save = useMutation({
    mutationFn: () => proposeTerm({ kind, language, material_type: mt.trim() || undefined, term: term.trim(), preferred: needsPreferred ? preferred.trim() : undefined }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The word was proposed. Someone else approves it."), "good"); sheet.close(); },
    onError: (e) => toast(errorSentence(e, t("The word was not saved. It may exist already.")), "bad"),
  });
  return (
    <div className="mx-rules-form">
      <h2 className="mx-card-t">{t("Add a word")}</h2>
      <Field label={t("Kind")}><Select value={kind} onChange={(e) => setKind(e.target.value as TermKind)} options={KINDS.map((k) => ({ value: k, label: kindWords(k) }))} /></Field>
      <Field label={t("Word as written")}><Input value={term} onChange={(e) => setTerm(e.target.value)} /></Field>
      {needsPreferred ? <Field label={kind === "unit" ? t("Unit code in SAP") : t("Governed phrase")} error={unitBad ? t("Use one of the unit codes of the system.") : undefined}><Input value={preferred} onChange={(e) => setPreferred(e.target.value)} /></Field> : null}
      <Field label={t("Language")}><Select value={language} onChange={(e) => setLanguage(e.target.value)} options={[{ value: "E", label: t("English") }, { value: "D", label: t("German") }]} /></Field>
      <Field label={t("Material type")} hint={t("Leave empty for every type.")}><Input value={mt} onChange={(e) => setMt(e.target.value)} /></Field>
      <Button variant="primary" disabled={!can("analyse") || bad || save.isPending} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => save.mutate()}>{t("Propose the word")}</Button>
    </div>
  );
}
