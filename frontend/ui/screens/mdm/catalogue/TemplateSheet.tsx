"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { previewTemplate, saveTemplate, type PartSource, type Template, type TemplateBody, type TemplatePart } from "@/lib/api/v2/normalisation";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, DataTable, EmptyState, ErrorState, Field, Input, Select, Skeleton, Toggle, useSheet, useToast } from "@/ui/kit";

/** The only fields a part can name. The editor offers exactly this list. */
export const SOURCES: PartSource[] = ["token", "MARA.GROES", "MARA.NORMT", "MARA.WRKST", "MARA.MFRPN", "T023T.WGBEZ"];
const sourceWords = (s: PartSource): string => (s === "token" ? t("A word of the old description") : s === "MARA.GROES" ? t("Size or dimension") : s === "MARA.NORMT" ? t("Industry standard") : s === "MARA.WRKST" ? t("Basic material") : s === "MARA.MFRPN" ? t("Manufacturer part number") : t("Material group text"));
const partWords = (p: TemplatePart["part"]): string => (p === "noun" ? t("Noun") : p === "modifier" ? t("Modifier") : p === "attribute" ? t("Attribute") : t("Fixed text"));
const statusWords = (s: string): string => (s === "conforms" ? t("Already follows") : s === "normalised" ? t("Words governed") : s === "reordered" ? t("Parts reordered") : s === "shortened" ? t("Shortened") : s === "too_long" ? t("Too long") : t("No noun found"));
const FIELD_LEN = 40;

const DEFAULT_BODY: TemplateBody = { parts: [{ part: "noun", source: "token", required: true }, { part: "modifier", source: "token", required: false }], separator: " ", case: "upper", abbreviate: true, max_len: FIELD_LEN };

/** Edit or create a description standard, with a live preview of 20 materials. Opens with a usable pattern and 40 characters. */
export function TemplateSheet({ arg }: { arg?: Template | null }) {
  const sheet = useSheet();
  const toast = useToast();
  const qc = useQueryClient();
  const fx = useFixture();
  const can = useCan();
  const [name, setName] = useState(arg?.name ?? "");
  const [mt, setMt] = useState(arg?.material_type ?? "");
  const [language, setLanguage] = useState(arg?.language ?? "E");
  const [body, setBody] = useState<TemplateBody>(arg?.body ?? DEFAULT_BODY);
  const setPart = (i: number, p: Partial<TemplatePart>) => setBody({ ...body, parts: body.parts.map((x, j) => (j === i ? { ...x, ...p } : x)) });
  const move = (i: number, d: number) => { const to = i + d; if (to < 0 || to >= body.parts.length) return; const parts = [...body.parts]; [parts[i], parts[to]] = [parts[to], parts[i]]; setBody({ ...body, parts }); };
  const preview = useQuery({
    queryKey: ["v2", "norm-preview", JSON.stringify(body), mt, language, fx], enabled: body.parts.length > 0,
    queryFn: () => previewTemplate({ body, material_type: mt, language, sample: 20 }), staleTime: 10000,
  });
  const bad = !name.trim() || body.parts.length === 0 || body.max_len < 1 || body.max_len > FIELD_LEN || !body.parts.some((p) => p.required);
  const draft = arg && arg.state === "draft";
  const save = useMutation({
    mutationFn: () => saveTemplate({ name: name.trim(), material_type: mt.trim(), language, body }, draft ? arg.id : undefined),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The standard was saved as a draft."), "good"); sheet.close(); },
    onError: (e) => toast(errorSentence(e, t("The standard was not saved.")), "bad"),
  });
  return (
    <div className="mx-rules-form">
      <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={t("Material type")} hint={t("Leave empty for every type.")}><Input value={mt} onChange={(e) => setMt(e.target.value)} /></Field>
      <Field label={t("Language")}><Select value={language} onChange={(e) => setLanguage(e.target.value)} options={[{ value: "E", label: t("English") }, { value: "D", label: t("German") }]} /></Field>
      <fieldset className="mx-col"><legend className="mx-cap">{t("Parts, in order")}</legend>
        {body.parts.map((p, i) => (
          <div key={i} className="mx-rules-row">
            <Select aria-label={t("Part {n}", { n: i + 1 })} value={p.part} onChange={(e) => setPart(i, { part: e.target.value as TemplatePart["part"] })} options={(["noun", "modifier", "attribute", "literal"] as const).map((x) => ({ value: x, label: partWords(x) }))} />
            <Select aria-label={t("Source of part {n}", { n: i + 1 })} value={p.source} onChange={(e) => setPart(i, { source: e.target.value as PartSource })} options={SOURCES.map((s) => ({ value: s, label: sourceWords(s) }))} />
            <Toggle label={t("Required")} checked={p.required} onChange={(v) => setPart(i, { required: v })} />
            <Button variant="ghost" disabled={i === 0} onClick={() => move(i, -1)} aria-label={t("Move part {n} up", { n: i + 1 })}>{t("Up")}</Button>
            <Button variant="ghost" disabled={i === body.parts.length - 1} onClick={() => move(i, 1)} aria-label={t("Move part {n} down", { n: i + 1 })}>{t("Down")}</Button>
            <Button variant="ghost" onClick={() => setBody({ ...body, parts: body.parts.filter((_, j) => j !== i) })} aria-label={t("Remove part {n}", { n: i + 1 })}>{t("Remove")}</Button>
          </div>
        ))}
        <Button variant="secondary" onClick={() => setBody({ ...body, parts: [...body.parts, { part: "attribute", source: "MARA.GROES", required: false }] })}>{t("Add a part")}</Button>
      </fieldset>
      <Field label={t("Separator")}><Input value={body.separator} onChange={(e) => setBody({ ...body, separator: e.target.value })} /></Field>
      <Field label={t("Case")}><Select value={body.case} onChange={(e) => setBody({ ...body, case: e.target.value as TemplateBody["case"] })} options={[{ value: "upper", label: t("Upper case") }, { value: "title", label: t("Title case") }, { value: "as_is", label: t("As written") }]} /></Field>
      <Field label={t("Longest description")} hint={t("The field holds at most {n} characters.", { n: FIELD_LEN })} error={body.max_len > FIELD_LEN || body.max_len < 1 ? t("Between 1 and {n}.", { n: FIELD_LEN }) : undefined}><Input type="number" value={body.max_len} onChange={(e) => setBody({ ...body, max_len: Number(e.target.value) })} /></Field>
      <Toggle label={t("Use approved abbreviations when too long")} checked={body.abbreviate} onChange={(v) => setBody({ ...body, abbreviate: v })} />
      <h3 className="mx-card-t">{t("Preview on 20 materials")}</h3>
      {body.parts.length === 0 ? <EmptyState heading={t("Add a part to see a preview")} />
        : preview.isPending ? <Skeleton lines={4} label={t("Loading the preview")} />
        : preview.isError || !preview.data ? <ErrorState heading={t("The preview could not be loaded")} retryLabel={t("Try again")} onRetry={() => void preview.refetch()} />
        : preview.data.items.length === 0 ? <EmptyState heading={t("No material to preview")} body={t("No description of this material type was stored yet.")} />
        : (
          <>
            <p role="status">{t("{n} of {m} already follow this standard", { n: preview.data.conforming, m: preview.data.total_sampled })}</p>
            <DataTable label={t("Preview")} rows={preview.data.items} rowKey={(r) => r.record_key} height={240}
              columns={[
                { key: "b", label: t("Before"), render: (r) => r.before },
                { key: "a", label: t("After"), render: (r) => r.after ?? t("No text fits") },
                { key: "s", label: t("What happened"), render: (r) => <Badge tone={r.status === "conforms" ? "go" : r.status === "too_long" || r.status === "no_noun" ? "stop" : "info"}>{statusWords(r.status)}</Badge> },
                { key: "d", label: t("Dropped"), render: (r) => r.dropped.join(", ") },
                { key: "u", label: t("Words not recognised"), render: (r) => r.unknown.join(", ") },
              ]} />
          </>
        )}
      <Button variant="primary" disabled={!can("manage_rules") || bad || save.isPending} title={can("manage_rules") ? undefined : roleReason("manage_rules")} onClick={() => save.mutate()}>{draft ? t("Save the draft") : t("Save as a draft")}</Button>
    </div>
  );
}
