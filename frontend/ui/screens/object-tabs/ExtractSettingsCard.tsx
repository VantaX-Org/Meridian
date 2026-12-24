"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getExtractSettings, putExtractSettings } from "@/lib/api/v2/attributes";
import { useFixture } from "@/lib/api/v2/fixture";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Button, Card, ErrorState, Field, Input, Skeleton, useToast } from "@/ui/kit";
import { is404 } from "./attrQueries";

const list = (s: string): string[] => s.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean);

/** The sentence a 422 carries: the API's own message (a string, or the first message of a validation list), else the fallback. */
export function validationSentence(err: unknown, fallback: string): string {
  const d = (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  if (typeof d === "string" && d.trim()) return d;
  if (Array.isArray(d)) {
    const m = (d[0] as { msg?: unknown } | undefined)?.msg;
    if (typeof m === "string" && m.trim()) return m;
  }
  return fallback;
}

/** Sources: which text languages and class types extraction reads for this tenant. Hidden when the server has no extraction. */
export function ExtractSettingsCard() {
  const fx = useFixture();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["attrs", fx, "extract-settings"], queryFn: getExtractSettings, retry: false });
  const [edit, setEdit] = useState(false);
  const [langs, setLangs] = useState("");
  const [types, setTypes] = useState("");
  const save = useMutation({
    mutationFn: () => putExtractSettings({ text_languages: list(langs), class_types: list(types) }),
    onSuccess: () => { setEdit(false); void qc.invalidateQueries({ queryKey: ["attrs", fx, "extract-settings"] }); toast(t("Sources saved"), "good"); },
    onError: (e) => toast(validationSentence(e, t("The sources could not be saved.")), "bad"),
  });
  if (is404(q.error)) return null;
  if (q.isLoading) return <Skeleton lines={2} label={t("Loading sources")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The sources could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const s = q.data;
  const allowed = can("manage_settings");
  const open = () => { setLangs(s.text_languages.join(", ")); setTypes(s.class_types.join(", ")); setEdit(true); };
  return (
    <Card title={t("Sources")} sub={t("What extraction reads to find attributes in text")}
      action={edit ? undefined : <Button variant="secondary" disabled={!allowed} title={allowed ? undefined : roleReason("manage_settings")} onClick={open}>{t("Change")}</Button>}>
      {edit ? (
        <div className="mx-col">
          <Field label={t("Text languages")} hint={t("One or two letters or digits each, separated by commas")}><Input value={langs} onChange={(e) => setLangs(e.target.value)} /></Field>
          <Field label={t("Class types")} hint={t("Three letters or digits each, separated by commas")}><Input value={types} onChange={(e) => setTypes(e.target.value)} /></Field>
          <div className="mx-links">
            <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate()}>{t("Save")}</Button>
            <Button variant="ghost" disabled={save.isPending} onClick={() => setEdit(false)}>{t("Cancel")}</Button>
          </div>
        </div>
      ) : (
        <dl className="mx-col">
          <div><dt className="mx-cap">{t("Text languages")}</dt><dd>{s.text_languages.join(", ")}</dd></div>
          <div><dt className="mx-cap">{t("Class types")}</dt><dd>{s.class_types.join(", ")}</dd></div>
        </dl>
      )}
      <p className="mx-muted">{t("Takes effect at the next extraction.")}</p>
    </Card>
  );
}
