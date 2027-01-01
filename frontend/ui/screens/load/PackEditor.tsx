"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { RoleNote, roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { getMappingPack, getMappingPacks, saveMappingPack, validateMappingPack, type PackValidation } from "@/lib/api/v2/migration";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, Select, Skeleton, Textarea, useToast } from "@/ui/kit";

/** Parse the editor's text; null when it is not JSON or not an object. */
export function parsePack(text: string): Record<string, unknown> | null {
  try {
    const v: unknown = JSON.parse(text);
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** A mapping pack as data: read it, edit it, check every name it uses against a destination, save it as the next
 * version. The pack is edited as JSON (the same structure as its YAML); every save is kept and audited. */
export function PackEditor() {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const mayEdit = can("manage_rules");
  const packs = useQuery({ queryKey: ["ui", "load", fx, "mapping-packs"], queryFn: getMappingPacks, staleTime: 60000 });
  const sys = useQuery({ queryKey: ["v2", "systems", fx], queryFn: getSystemsExtended, staleTime: 30000 });
  const dests = (sys.data ?? []).filter((s) => s.system_type === "successfactors");
  const [pick, setPick] = useState("");
  const id = pick || packs.data?.packs[0]?.pack || "";
  const pack = useQuery({ queryKey: ["ui", "load", fx, "mapping-pack", id], queryFn: () => getMappingPack(id), enabled: !!id });
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [dest, setDest] = useState("");
  const [checked, setChecked] = useState<PackValidation | null>(null);
  const text = drafts[id] ?? (pack.data ? JSON.stringify(pack.data.body, null, 2) : "");
  const parsed = parsePack(text);
  const dirty = id in drafts;
  const validate = useMutation({
    mutationFn: () => validateMappingPack(id, { targetSystemId: dest || dests[0]?.id }),
    onSuccess: setChecked,
    onError: (e) => toast(errorSentence(e, t("The pack could not be checked")), "bad"),
  });
  const save = useMutation({
    mutationFn: () => saveMappingPack(id, parsed ?? {}, note),
    onSuccess: (r) => {
      toast(t("Saved as version {v}", { v: r.version }), "good");
      setDrafts((d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== id)));
      setNote("");
      void qc.invalidateQueries({ queryKey: ["ui", "load", fx, "mapping-pack", id] });
      void qc.invalidateQueries({ queryKey: ["ui", "load", fx, "mapping-packs"] });
    },
    onError: (e) => toast(errorSentence(e, t("The pack was not saved")), "bad"),
  });
  const issues = checked ? [...checked.errors, ...checked.warnings] : [];

  return (
    <Card title={t("Mapping packs")} sub={t("How a source's fields reach the destination. Data, not code: edit it, check it, save it as a new version.")}>
      {packs.isLoading ? <Skeleton lines={3} label={t("Loading the mapping packs")} /> : packs.isError ? (
        <ErrorState heading={t("The mapping packs could not be loaded")} retryLabel={t("Retry")} onRetry={() => void packs.refetch()} />
      ) : !packs.data?.packs.length ? (
        <EmptyState heading={t("No mapping pack yet")} body={t("The shipped packs appear here once the server is updated.")} />
      ) : (
        <>
          <div className="mx-links">
            <Field label={t("Pack")}>
              <Select value={id} onChange={(e) => { setPick(e.target.value); setChecked(null); }}
                options={packs.data.packs.map((p) => ({ value: p.pack, label: `${p.title || p.pack}${p.latest_version ? ` (${t("version {v}", { v: p.latest_version })})` : ""}` }))} />
            </Field>
            <Field label={t("Check against")}>
              <Select value={dest || dests[0]?.id || ""} onChange={(e) => setDest(e.target.value)} disabled={!dests.length}
                options={dests.length ? dests.map((s) => ({ value: s.id, label: s.name })) : [{ value: "", label: t("No SuccessFactors destination yet") }]} />
            </Field>
          </div>
          {pack.isLoading ? <Skeleton lines={8} label={t("Loading the pack")} /> : pack.isError ? (
            <ErrorState heading={t("The pack could not be loaded")} retryLabel={t("Retry")} onRetry={() => void pack.refetch()} />
          ) : (
            <>
              <Field label={t("The pack, as JSON")} error={parsed ? undefined : t("This is not valid JSON. Fix it before checking or saving.")}
                hint={pack.data?.version ? t("Saved version {v} of {n}", { v: pack.data.version, n: formatInt(pack.data.versions.length) }) : t("The shipped pack; your first save becomes version 1.")}>
                <Textarea mono rows={18} value={text} onChange={(e) => { setDrafts({ ...drafts, [id]: e.target.value }); setChecked(null); }} spellCheck={false} />
              </Field>
              <div className="mx-links">
                <Field label={t("Why it changed")}><Input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} /></Field>
                <Button variant="secondary" onClick={() => validate.mutate()} disabled={validate.isPending || dirty}
                  title={dirty ? t("Save first: the check reads the saved pack.") : t("Checks every name against the destination's cached metadata. Nothing is sent.")}>
                  {validate.isPending ? t("Working…") : t("Check the names")}
                </Button>
                <RoleNote may={mayEdit} action="manage_rules" />
                <Button variant="primary" onClick={() => save.mutate()} disabled={!mayEdit || !dirty || !parsed || save.isPending}
                  title={!mayEdit ? roleReason("manage_rules") : !dirty ? t("Nothing changed yet.") : undefined}>
                  {save.isPending ? t("Working…") : t("Save as a new version")}
                </Button>
              </div>
            </>
          )}
          {checked ? (
            <section aria-label={t("Check result")}>
              <p role="status">
                {checked.valid ? <Badge tone="go">{t("Every name exists")}</Badge> : <Badge tone="stop">{t("Names missing")}</Badge>}{" "}
                {t("{e} errors, {w} warnings.", { e: formatInt(checked.errors.length), w: formatInt(checked.warnings.length) })}{" "}
                {checked.target_note ?? (checked.checked.target ? null : t("The destination was not checked."))}
              </p>
              {issues.length ? (
                <DataTable
                  label={t("What the check found")}
                  rows={issues}
                  rowKey={(x) => `${x.level}${x.where}${x.name}`}
                  columns={[
                    { key: "level", label: t("Level"), sort: (x) => x.level, render: (x) => <Badge tone={x.level === "error" ? "stop" : "watch"}>{x.level === "error" ? t("Error") : t("Warning")}</Badge> },
                    { key: "name", label: t("Name"), render: (x) => <FieldChip code={x.name} description={x.where} /> },
                    { key: "message", label: t("What is wrong"), render: (x) => x.message },
                  ]}
                />
              ) : null}
            </section>
          ) : null}
        </>
      )}
    </Card>
  );
}
