"use client";

import "@/ui/screens/rules/w5.css";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { applyPack, checkPack, deleteLayer, exportPack, getPackHistory, getPackKeys, listLayers, removeKey, saveLayer, savePackFile, trustKey, type Layer, type PackApplied, type PackCheck, type PackFile } from "@/lib/api/v2/rule-packs";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, Field, FileDrop, Input, Select, Skeleton, Toggle, useToast } from "@/ui/kit";

const SECTIONS = ["layers", "toggles", "promotions", "authored_rules", "entries", "policy", "record_contracts"] as const;
const sectionName = (s: string) => ({ layers: t("Regions and countries"), toggles: t("Rules switched on or off"), promotions: t("Promoted rules"), authored_rules: t("Written and learned rules"), entries: t("Layer overrides"), policy: t("Policy packs"), record_contracts: t("Record contracts") } as Record<string, string>)[s] ?? s;

/** How a pack check reads in words, by the reason code the API gives (rule_pack.verify). Exported for the test. */
export function signatureState(c: Pick<PackCheck, "verified" | "signer" | "key_id" | "code">): { tone: "go" | "watch" | "stop"; text: string; tampered: boolean } {
  const tampered = c.code === "tampered";
  if (tampered) return { tone: "stop", text: t("The file was changed after it was signed"), tampered };
  if (c.code === "unsigned" || c.signer === "none") return { tone: "watch", text: t("Not signed"), tampered };
  if (c.verified) return { tone: "go", text: c.signer === "vendor" ? t("Signed by Meridian") : t("Signed by {label}", { label: c.key_id ?? "" }), tampered };
  if (c.code === "untrusted_key") return { tone: "watch", text: t("Signed by a key you have not trusted: {key}", { key: c.key_id ?? "" }), tampered };
  return { tone: "stop", text: t("The signature does not verify"), tampered };
}

function Layers({ edit }: { edit: boolean }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["pack", fx, "layers"], queryFn: listLayers, retry: false });
  const [kind, setKind] = useState<"region" | "country">("region");
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [countries, setCountries] = useState("");
  const done = () => void qc.invalidateQueries({ queryKey: ["pack"] });
  const add = useMutation({ mutationFn: () => saveLayer({ kind, code: code.trim().toUpperCase(), name: name.trim(), countries: countries.split(",").map((c) => c.trim().toUpperCase()).filter(Boolean) }), onSuccess: () => { setCode(""); setName(""); setCountries(""); done(); toast(t("Saved"), "good"); }, onError: (e) => toast(errorSentence(e, t("The layer could not be saved.")), "bad") });
  const del = useMutation({ mutationFn: (id: string) => deleteLayer(id), onSuccess: done, onError: (e) => toast(errorSentence(e, t("The layer could not be removed.")), "bad") });
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading regions and countries")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The regions and countries could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  return (
    <div className="mx-col">
      {!q.data.enabled ? <p className="mx-muted">{t("Layers are off: only the global layer applies. Regional and country rows are saved but do not change any run.")}</p> : null}
      {q.data.unresolved.length ? <p role="alert">{t("These layers could not be placed on company codes or plants: {list}", { list: q.data.unresolved.join(", ") })}</p> : null}
      {q.data.items.length ? (
        <DataTable<Layer> label={t("Regions and countries")} rows={q.data.items} rowKey={(l) => l.id} columns={[
          { key: "k", label: t("Kind"), render: (l) => (l.kind === "region" ? t("Region") : t("Country")) },
          { key: "c", label: t("Code"), render: (l) => <span className="w5-mono">{l.code}</span> },
          { key: "n", label: t("Name"), render: (l) => l.name },
          { key: "co", label: t("Countries"), render: (l) => l.countries.join(", ") },
          { key: "e", label: t("Overrides"), align: "end", render: (l) => l.entries ?? 0 },
          { key: "d", label: t("Remove"), render: (l) => (edit ? <Button variant="ghost" disabled={!!l.entries || del.isPending} title={l.entries ? t("Remove its overrides first.") : undefined} onClick={() => del.mutate(l.id)}>{t("Remove")}</Button> : "") },
        ]} />
      ) : <p className="mx-muted">{t("No region or country layers yet. Every rule applies everywhere.")}</p>}
      {edit ? (
        <div className="mx-col">
          <Field label={t("Kind")}><Select value={kind} onChange={(e) => setKind(e.target.value as "region" | "country")} options={[{ value: "region", label: t("Region") }, { value: "country", label: t("Country") }]} /></Field>
          <Field label={t("Code")}><Input value={code} onChange={(e) => setCode(e.target.value)} /></Field>
          <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          {kind === "region" ? <Field label={t("Countries")} hint={t("Country keys separated by commas, such as ZA, DE")}><Input value={countries} onChange={(e) => setCountries(e.target.value)} /></Field> : null}
          <Button variant="secondary" disabled={!code.trim() || !name.trim() || add.isPending} title={code.trim() && name.trim() ? undefined : t("Fill in the fields above first.")} onClick={() => add.mutate()}>{t("Add the layer")}</Button>
        </div>
      ) : null}
    </div>
  );
}

function Export({ edit }: { edit: boolean }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [id, setId] = useState("");
  const [ver, setVer] = useState("1");
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [layers, setLayers] = useState<string[]>(["global"]);
  const [inc, setInc] = useState<string[]>([...SECTIONS]);
  const [out, setOut] = useState<PackFile | null>(null);
  const fx = useFixture();
  const lay = useQuery({ queryKey: ["pack", fx, "layers"], queryFn: listLayers, retry: false });
  const go = useMutation({ mutationFn: () => exportPack({ pack_id: id.trim(), pack_version: ver.trim(), name: name.trim(), description: desc.trim(), layers, include: inc }), onSuccess: (f) => { setOut(f); savePackFile(f); void qc.invalidateQueries({ queryKey: ["pack"] }); }, onError: (e) => toast(errorSentence(e, t("The pack could not be exported.")), "bad") });
  const flip = (list: string[], v: string, set: (x: string[]) => void) => set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  const left = out?.guard?.stripped?.length ?? 0;
  return (
    <div className="mx-col">
      <p className="mx-muted">{t("A pack holds rules and settings only. No record, key or sample goes into it.")}</p>
      <Field label={t("Pack id")}><Input value={id} onChange={(e) => setId(e.target.value)} /></Field>
      <Field label={t("Version")}><Input value={ver} onChange={(e) => setVer(e.target.value)} /></Field>
      <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={t("Description")} hint={t("Optional")}><Input value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
      <div className="w5-verdicts" role="group" aria-label={t("Layers to include")}>
        <Toggle label={t("Global")} checked={layers.includes("global")} onChange={() => flip(layers, "global", setLayers)} />
        {(lay.data?.items ?? []).map((l) => <Toggle key={l.id} label={`${l.kind === "region" ? t("Region") : t("Country")} ${l.code}`} checked={layers.includes(`${l.kind}:${l.code}`)} onChange={() => flip(layers, `${l.kind}:${l.code}`, setLayers)} />)}
      </div>
      <div className="w5-verdicts" role="group" aria-label={t("What to include")}>
        {SECTIONS.map((s) => <Toggle key={s} label={sectionName(s)} checked={inc.includes(s)} onChange={() => flip(inc, s, setInc)} />)}
      </div>
      <Button variant="primary" disabled={!edit || !id.trim() || !name.trim() || !ver.trim() || go.isPending} title={!edit ? roleReason("manage_settings") : id.trim() && name.trim() && ver.trim() ? undefined : t("Fill in the fields above first.")} onClick={() => go.mutate()}>{t("Export and sign")}</Button>
      {out ? (
        <div role="status" className="w5-item">
          <span><Badge tone="go">{t("Signed")}</Badge> {t("Signed with key {key}", { key: out.signature?.key_id ?? "" })}</span>
          <span className="mx-muted">{t("Give the key id to the tenant that imports this pack, outside this system.")}</span>
          {left ? <span>{t("{n} value lists were left out because they hold record values", { n: left })}</span> : null}
        </div>
      ) : null}
    </div>
  );
}

function Import({ edit }: { edit: boolean }) {
  const fx = useFixture();
  const toast = useToast();
  const qc = useQueryClient();
  const [file, setFile] = useState<unknown>(null);
  const [fname, setFname] = useState("");
  const [bad, setBad] = useState("");
  const [take, setTake] = useState<string[]>([]);
  const [applied, setApplied] = useState<PackApplied | null>(null);
  const check = useMutation({ mutationFn: (f: unknown) => checkPack(f) });
  const apply = useMutation({ mutationFn: () => applyPack(file, take), onSuccess: (r) => { setApplied(r); void qc.invalidateQueries({ queryKey: ["pack"] }); void qc.invalidateQueries({ queryKey: ["rules"] }); }, onError: (e) => toast(errorSentence(e, t("The pack could not be applied.")), "bad") });
  const pick = async (f: File | null) => {
    setApplied(null); setTake([]); setBad(""); check.reset();
    if (!f) return;
    let parsed: unknown;
    try { parsed = JSON.parse(await f.text()); } catch { setBad(t("{name} is not a JSON file.", { name: f.name })); return; }
    setFname(f.name); setFile(parsed); check.mutate(parsed);
  };
  const c = check.data;
  const sig = c ? signatureState(c) : null;
  const conflicts = c?.diff.conflicts ?? [];
  const rows = c ? Object.entries(c.diff.sections).map(([section, v]) => ({ section, ...v })) : [];
  return (
    <div className="mx-col">
      <FileDrop accept=".json,application/json" label={t("Load a rule pack")} status={bad || fname || t("Drop a rule pack here or choose one. You see the signature and the changes before anything is applied.")} onFile={(f) => void pick(f)} />
      {check.isPending ? <Skeleton lines={4} label={t("Checking the pack")} /> : null}
      {check.isError ? <ErrorState heading={t("The pack could not be read")} body={errorSentence(check.error, "")} retryLabel={t("Try again")} onRetry={() => check.mutate(file)} /> : null}
      {c && sig ? (
        <>
          <p role={sig.tampered ? "alert" : "status"}><Badge tone={sig.tone}>{sig.text}</Badge> {c.key_id ? <span className="w5-mono">{t("Key {key}", { key: c.key_id })}</span> : null}</p>
          {c.reason && !sig.tampered ? <p className="mx-muted">{c.reason}</p> : null}
          {c.guard?.stripped?.length ? <p>{t("{n} value lists were left out because they hold record values", { n: c.guard.stripped.length })}</p> : null}
          {c.guard?.excluded?.length ? <p>{t("{n} rules were left out of the pack", { n: c.guard.excluded.length })}</p> : null}
          <p>{t("{add} to add, {change} to change, {same} unchanged, {kept} kept.", { ...c.diff.totals })}</p>
          <DataTable label={t("Pack changes")} rows={rows} rowKey={(r) => r.section} columns={[
            { key: "section", label: t("Section"), render: (r) => sectionName(r.section) },
            { key: "add", label: t("Add"), align: "end", render: (r) => r.add },
            { key: "change", label: t("Change"), align: "end", render: (r) => r.change },
            { key: "same", label: t("Unchanged"), align: "end", render: (r) => r.same },
            { key: "kept", label: t("Kept"), align: "end", render: (r) => r.kept },
          ]} />
          {conflicts.length ? (
            <fieldset className="mx-col">
              <legend>{t("Changed here since an earlier import")}</legend>
              {conflicts.map((i) => (
                <Field key={`${i.section}:${i.key}`} label={i.key}>
                  <Select value={take.includes(`${i.section}:${i.key}`) ? "pack" : "keep"} onChange={(e) => setTake((x) => (e.target.value === "pack" ? [...x, `${i.section}:${i.key}`] : x.filter((k) => k !== `${i.section}:${i.key}`)))} options={[{ value: "keep", label: t("Keep what you have") }, { value: "pack", label: t("Take from the pack") }]} />
                </Field>
              ))}
            </fieldset>
          ) : null}
          <Button variant="primary" disabled={!edit || sig.tampered || !c.can_apply || apply.isPending || !!applied || c.diff.totals.add + c.diff.totals.change === 0}
            title={!edit ? roleReason("manage_settings") : sig.tampered ? t("The file was changed after it was signed") : !c.can_apply ? t("This pack is not verified, so it cannot be applied.") : c.diff.totals.add + c.diff.totals.change === 0 ? t("Nothing to apply. The pack matches this tenant.") : undefined} onClick={() => apply.mutate()}>{t("Apply the pack")}</Button>
          {applied ? (
            <p role="status">{t("Pack applied.")}{applied.reviews.length ? <> {t("{n} rules wait for a sample review", { n: applied.reviews.length })}{" "}<Button variant="ghost" href={withFixture("/rules?view=learned", fx)}>{t("Open the rules")}</Button></> : null}{applied.unknown_rules.length ? <> {t("Skipped, not in this release: {list}", { list: applied.unknown_rules.join(", ") })}</> : null}</p>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function Keys({ edit }: { edit: boolean }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["pack", fx, "keys"], queryFn: getPackKeys, retry: false });
  const [pub, setPub] = useState("");
  const [kid, setKid] = useState("");
  const [label, setLabel] = useState("");
  const done = () => void qc.invalidateQueries({ queryKey: ["pack"] });
  const add = useMutation({ mutationFn: () => trustKey(pub.trim(), kid.trim(), label.trim()), onSuccess: () => { setPub(""); setKid(""); setLabel(""); done(); }, onError: (e) => toast(errorSentence(e, t("The key could not be added.")), "bad") });
  const del = useMutation({ mutationFn: (id: string) => removeKey(id), onSuccess: done });
  const hist = useQuery({ queryKey: ["pack", fx, "history"], queryFn: getPackHistory, retry: false });
  if (q.isLoading) return <Skeleton lines={3} label={t("Loading keys")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The keys could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const h = hist.data;
  return (
    <div className="mx-col">
      {q.data.own ? <p>{t("Your key id: {key}", { key: q.data.own.key_id })} <code className="w5-mono">{q.data.own.public_key}</code></p> : <p className="mx-muted">{t("Your key is made when you first export a pack.")}</p>}
      {q.data.trusted.length ? (
        <DataTable label={t("Trusted keys")} rows={q.data.trusted} rowKey={(k) => k.id} columns={[
          { key: "l", label: t("Belongs to"), render: (k) => k.label },
          { key: "k", label: t("Key id"), render: (k) => <span className="w5-mono">{k.key_id}</span> },
          { key: "d", label: t("Remove"), render: (k) => (edit ? <Button variant="ghost" disabled={del.isPending} onClick={() => del.mutate(k.key_id)}>{t("Remove")}</Button> : "") },
        ]} />
      ) : <p className="mx-muted">{t("No key is trusted yet. A pack from another tenant cannot be applied until you trust its key.")}</p>}
      {edit ? (
        <div className="mx-col">
          <Field label={t("Public key")} hint={t("Paste the key and check its key id with the tenant that exported the pack.")}><Input value={pub} onChange={(e) => setPub(e.target.value)} /></Field>
          <Field label={t("Key id")} hint={t("The key id the exporter read out. A key id that does not match the public key is refused.")}><Input value={kid} onChange={(e) => setKid(e.target.value)} /></Field>
          <Field label={t("Belongs to")}><Input value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
          <Button variant="secondary" disabled={!pub.trim() || !kid.trim() || !label.trim() || add.isPending} title={pub.trim() && kid.trim() && label.trim() ? undefined : t("Fill in the fields above first.")} onClick={() => add.mutate()}>{t("Trust this key")}</Button>
        </div>
      ) : null}
      {h && !h.exports.length && !h.imports.length ? <EmptyState heading={t("No rule pack has been exported or imported")} /> : h ? (
        <DataTable label={t("Pack history")} rows={[...h.exports.map((r) => ({ ...r, dir: "export", by: r.created_by_label })), ...h.imports.map((r) => ({ ...r, dir: "import", by: r.imported_by_label }))]} rowKey={(r) => `${r.dir}${r.id}`} columns={[
          { key: "d", label: t("Direction"), render: (r) => (r.dir === "export" ? t("Exported") : t("Imported")) },
          { key: "n", label: t("Pack"), render: (r) => `${r.name} ${r.pack_version}` },
          { key: "s", label: t("Hash"), render: (r) => <span className="w5-mono">{r.sha256.slice(0, 16)}</span> },
          { key: "k", label: t("Key id"), render: (r) => <span className="w5-mono">{r.key_id ?? ""}</span> },
          { key: "b", label: t("By"), render: (r) => r.by ?? "" },
        ]} />
      ) : null}
    </div>
  );
}

/** Rule packs: regions and countries, export a signed pack, check and apply one, and the keys that are trusted. Hidden when the server has no rule packs. */
export function RulePackPanel({ edit }: { edit: boolean }) {
  const fx = useFixture();
  const can = useCan();
  const probe = useQuery({ queryKey: ["pack", fx, "layers"], queryFn: listLayers, retry: false });
  if ((probe.error as { response?: { status?: number } } | null)?.response?.status === 404) return null;
  const ed = edit && can("manage_settings");
  return (
    <>
      <Card title={t("Regions and countries")} sub={t("Layers let one rule behave differently in a region or country. Every override is listed.")}><Layers edit={ed} /></Card>
      <Card title={t("Export a rule pack")} sub={t("Rules and settings as one signed file, with no data.")}><Export edit={ed} /></Card>
      <Card title={t("Import a rule pack")} sub={t("Check the signature and the changes before anything is applied.")}><Import edit={ed} /></Card>
      <Card title={t("Trusted keys")} sub={t("A pack from another tenant applies only when its key is trusted here.")}><Keys edit={ed} /></Card>
    </>
  );
}
