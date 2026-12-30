"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { clearCatalogueCache, putSystemOverrides, type OverrideEntry, type SystemOverrides, type SystemOverridesBody } from "@/lib/api/v2/sys";
import { useSystemOverrides } from "@/lib/v2/sys-queries";
import { useV2Session } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import { Button, Card, DataTable, Field, FieldChip, Input, Textarea, useToast } from "@/ui/kit";
import { errMsg, Gate, when } from "./shared";

/** "KEY = value" lines to a map; a line without "=" is kept as a problem. */
export function parsePairs(text: string): { map: Record<string, string>; bad: string[] } {
  const map: Record<string, string> = {};
  const bad: string[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const i = line.indexOf("=");
    const k = i > 0 ? line.slice(0, i).trim() : "";
    const v = i > 0 ? line.slice(i + 1).trim() : "";
    if (k && v) map[k] = v;
    else bad.push(line);
  }
  return { map, bad };
}

const pairs = (e: OverrideEntry[]): string => e.map((x) => `${x.key} = ${x.value}`).join("\n");

/** The body to save from the edited text: every list replaces the stored one. */
export function bodyFrom(v: { sources: string; aliases: string; excluded: string; locale: string; pageSize: string }): { body: SystemOverridesBody; bad: string[] } {
  const s = parsePairs(v.sources);
  const a = parsePairs(v.aliases);
  const n = v.pageSize.trim() ? Number(v.pageSize.trim()) : null;
  return {
    body: {
      sources: s.map, set_aliases: a.map,
      excluded_sets: v.excluded.split("\n").map((x) => x.trim()).filter(Boolean),
      locale: v.locale.trim() || null, page_size: n !== null && Number.isFinite(n) ? n : null,
    },
    bad: [...s.bad, ...a.bad],
  };
}

const found = (f: boolean | null): string => (f === null ? t("Catalogue not read yet") : f ? t("Found on this system") : t("Not on this system"));

/** One system's extract corrections: what is stored, whether the system's own catalogue has each, the edit and its audit trail. */
export function OverridesCard({ id }: { id: string }) {
  const q = useSystemOverrides(id);
  return (
    <Card title={t("Extract corrections")} sub={t("Corrections found on this system: they apply to this system only, from its next run.")}>
      <Gate q={q} empty={null}>{(d) => <Editor key={d.updated_at ?? "new"} id={id} d={d} />}</Gate>
    </Card>
  );
}

function Editor({ id, d }: { id: string; d: SystemOverrides }) {
  const qc = useQueryClient();
  const toast = useToast();
  const me = useV2Session();
  const manage = me.can("manage_systems");
  const [v, setV] = useState({
    sources: pairs(d.sources), aliases: pairs(d.set_aliases), excluded: d.excluded_sets.map((x) => x.key).join("\n"),
    locale: d.locale ?? "", pageSize: d.page_size ? String(d.page_size) : "",
  });
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState<string[]>([]);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV((p) => ({ ...p, [k]: e.target.value }));
  const act = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try { await fn(); toast(done, "good"); await qc.invalidateQueries({ queryKey: ["v2"] }); } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(false); }
  };
  const save = () => {
    const r = bodyFrom(v);
    setBad(r.bad);
    if (r.bad.length) return;
    void act(() => putSystemOverrides(id, r.body), t("Corrections saved."));
  };
  const rows = [
    ...d.sources.map((e) => ({ ...e, kind: t("Source") })),
    ...d.set_aliases.map((e) => ({ ...e, kind: t("Set alias") })),
    ...d.excluded_sets.map((e) => ({ ...e, kind: t("Excluded set") })),
  ];
  const wait = busy ? t("Wait for the last action to finish.") : undefined;
  return (
    <div className="mx-col">
      <p>{d.catalogue
        ? t("Catalogue read {fetched}, checked {checked}; pre-flight {pre}.", { fetched: when(d.catalogue.fetched_at), checked: when(d.catalogue.checked_at), pre: when(d.catalogue.preflight_at) })
        : t("The catalogue is read on the next run.")}</p>
      {rows.length ? (
        <DataTable columns={[
          { key: "kind", label: t("Kind"), render: (r) => r.kind },
          { key: "key", label: t("Field or set"), render: (r) => <FieldChip code={r.key} /> },
          { key: "value", label: t("Read from"), render: (r) => <FieldChip code={r.value} /> },
          { key: "found", label: t("On this system"), render: (r) => found(r.found) },
        ]} rows={rows} rowKey={(r) => `${r.kind}-${r.key}`} label={t("Extract corrections of this system")} height={220} />
      ) : <p>{t("No corrections: the shipped defaults and the dictionary apply.")}</p>}
      {manage ? (
        <>
          <Field label={t("Sources")} hint={t("One per line: TABLE.FIELD = Entity.property")} error={bad.length ? t("Not TABLE.FIELD = Entity.property: {lines}", { lines: bad.join(", ") }) : undefined}>
            <Textarea mono rows={4} value={v.sources} spellCheck={false} onChange={set("sources")} />
          </Field>
          <Field label={t("Set aliases")} hint={t("One per line: the dictionary's entity set = this system's set")}>
            <Textarea mono rows={3} value={v.aliases} spellCheck={false} onChange={set("aliases")} />
          </Field>
          <Field label={t("Excluded sets")} hint={t("One entity set per line; never requested on this system")}>
            <Textarea mono rows={3} value={v.excluded} spellCheck={false} onChange={set("excluded")} />
          </Field>
          <Field label={t("Label locale")} hint={t("For example de_DE; empty uses the system's default language")}>
            <Input value={v.locale} onChange={set("locale")} />
          </Field>
          <Field label={t("Page size")} hint={t("1 to 1000 records per request; empty uses Meridian's default of 1000")}>
            <Input value={v.pageSize} inputMode="numeric" onChange={set("pageSize")} />
          </Field>
          <Button variant="primary" disabled={busy} title={wait} onClick={save}>{busy ? t("Saving") : t("Save corrections")}</Button>
          <Button variant="secondary" disabled={busy} title={wait} onClick={() => void act(() => clearCatalogueCache(id), t("The catalogue is read again on the next run."))}>{t("Read the catalogue again")}</Button>
        </>
      ) : <p>{t("Ask a programme lead for the manage systems permission.")}</p>}
      <details>
        <summary>{t("Shipped defaults ({n})", { n: Object.keys(d.builtin).length })}</summary>
        <DataTable columns={[
          { key: "k", label: t("Field"), render: (r) => <FieldChip code={r.k} /> },
          { key: "v", label: t("Read from"), render: (r) => <FieldChip code={r.v} /> },
        ]} rows={Object.entries(d.builtin).map(([k, val]) => ({ k, v: val }))} rowKey={(r) => r.k} label={t("Shipped defaults")} height={200} />
      </details>
      {d.history.length ? (
        <DataTable columns={[
          { key: "at", label: t("When"), render: (r) => when(r.at) },
          { key: "actor", label: t("Who"), render: (r) => r.actor ?? t("System") },
          { key: "what", label: t("What changed"), render: (r) => changed(r.before, r.after) },
        ]} rows={d.history} rowKey={(r) => `${r.at}-${r.actor ?? ""}`} label={t("Changes to the corrections")} height={180} />
      ) : null}
    </div>
  );
}

/** The parts of the corrections a change touched, by name. */
export function changed(before: Record<string, unknown> | null, after: Record<string, unknown> | null): string {
  if (after && "catalogue_cache" in after) return t("Catalogue read again");
  const names: Record<string, string> = { sources: t("Sources"), set_aliases: t("Set aliases"), excluded_sets: t("Excluded sets"), locale: t("Label locale"), page_size: t("Page size") };
  const keys = Object.keys(names).filter((k) => JSON.stringify(before?.[k] ?? null) !== JSON.stringify(after?.[k] ?? null));
  return keys.map((k) => names[k]).join(", ") || t("No change");
}
