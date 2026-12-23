"use client";

/**
 * One signed evidence pack: what was handed over, in counts and totals, and the proof that it has not changed since.
 * The signature shows the pack was not altered after signing by anyone without the tenant's key. It cannot show the key was never misused by someone who holds both the database owner role and the key-encryption key.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { formatInt, formatPct } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { errorSentence } from "@/lib/api/v2/client";
import { t } from "@/lib/v2/i18n";
import { downloadPack, verifyPack, type CheckName, type LandedObject, type ManifestObject, type PackDetail, type PackSummary, type ValueTotal, type VerifyResult } from "@/lib/api/v2/evidence";
import { Badge, Button, Card, DataTable, ErrorState, FieldChip, Sheet, Skeleton, StatTile, useToast } from "@/ui/kit";
import { humanize, when } from "./common";
import { stageName, unitText } from "./forecastText";
import { invalidateLoad, usePack } from "./hooks";
import "./w4.css";

export const checkText = (c: CheckName | string): string =>
  c === "manifest_hash" ? t("The manifest still matches its hash") : c === "signature" ? t("The signature matches the hash") : c === "audit_anchor" ? t("The audit chain holds the pack") : c === "ledger_head" ? t("The decision ledger reaches the recorded position") : c === "attachments" ? t("The attached lists match their hashes") : c === "files" ? t("The load file copy matches") : humanize(c);

/** One value total as the manifest holds it: the decimal string, with its own currency or unit. Totals of different currencies are never added. */
const total = (v: ValueTotal): string => (v.withheld || v.sum === null ? t("{f}: withheld, fewer than five records", { f: v.field }) : `${v.field}: ${v.unit ?? t("unit not stated")} ${v.sum}`);

function Mono({ label, value }: { label: string; value: string }) {
  const toast = useToast();
  const copy = () => { void navigator.clipboard?.writeText(value).then(() => toast(t("Copied."), "good"), () => toast(t("It could not be copied."), "bad")); };
  return <p><strong>{label}</strong><br /><code className="w4-mono">{value}</code> <Button variant="ghost" title={t("Copy {what}", { what: label })} onClick={copy}>{t("Copy")}</Button></p>;
}

function Totals({ pack }: { pack: PackDetail }) {
  const landed = new Map((pack.manifest.landed?.objects ?? []).map((o) => [`${o.table}|${o.org_unit}`, o]));
  return (
    <DataTable<ManifestObject> label={t("Counts and totals")} rows={pack.manifest.objects} rowKey={(o) => `${o.table}|${o.org_unit}`} columns={[
      { key: "m", label: t("Object"), render: (o) => <FieldChip code={o.module} description={humanize(o.module)} /> },
      { key: "t", label: t("Table"), render: (o) => <FieldChip code={o.table} /> },
      { key: "u", label: t("Organisational unit"), render: (o) => unitText(o.org_unit) },
      { key: "r", label: t("Records"), align: "end", sort: (o) => o.records, render: (o) => formatInt(o.records) },
      { key: "v", label: t("Value totals"), render: (o) => (o.value_totals.length ? <ul className="lb-list">{o.value_totals.map((v) => <li key={`${v.field}|${v.unit}`}>{total(v)}</li>)}</ul> : t("No amounts")) },
      ...(pack.manifest.landed ? [{
        key: "l", label: t("At the target"), render: (o: ManifestObject) => {
          const l: LandedObject | undefined = landed.get(`${o.table}|${o.org_unit}`);
          return l ? <span>{l.found === null ? t("Not compared") : t("{found} of {expected} found", { found: formatInt(l.found), expected: formatInt(l.expected) })} <Badge tone={l.totals_agree ? "go" : "stop"}>{l.totals_agree ? t("Agrees") : t("Differs")}</Badge>
            {l.totals_agree ? null : <ul className="lb-list"><li>{l.comparable ? t("Missing {n}, value differences {d}", { n: formatInt(l.missing), d: formatInt(l.value_differences.length) }) : t("This table could not be compared with the target.")}</li>{l.value_totals_found.map((v) => <li key={`${v.field}|${v.unit}`}>{total(v)}</li>)}</ul>}</span> : "";
        },
      }] : []),
    ]} />
  );
}

function Verified({ pack, result }: { pack: PackDetail; result: VerifyResult | null }) {
  const pruned = result?.checks.find((c) => c.name === "files")?.detail === "pruned";
  return (
    <div className="mx-col">
      {pruned ? <p className="mx-muted">{t("The load file copy is no longer kept. The pack still verifies.")}</p> : null}
      {result ? <ul className="lb-list" aria-label={t("Verification checks")}>{result.checks.map((c) => <li key={c.name}><Badge tone={c.ok ? "go" : "stop"}>{c.ok ? t("Passed") : t("Failed")}</Badge> {checkText(c.name)}</li>)}</ul> : null}
      <Card title={t("Counts and totals")} sub={t("Amounts are shown per currency or unit as the load file holds them")}><Totals pack={pack} /></Card>
      <Card title={t("Decisions and rules")}>
        <dl className="mx-tiles">
          <StatTile label={t("Decisions applied")} value={formatInt(pack.manifest.decisions.applied)} note={Object.entries(pack.manifest.decisions.by_decision).map(([k, n]) => `${humanize(k)} ${formatInt(n)}`).join(", ")} />
          <StatTile label={t("Rule set")} value={pack.manifest.rules.rule_set ?? t("n/a")} note={t("{n} rules", { n: formatInt(pack.manifest.rules.count) })} />
          <StatTile label={t("Ledger position")} value={pack.ledger_through_seq === null ? t("n/a") : formatInt(pack.ledger_through_seq)} note={t("The last decision the pack covers")} />
          {pack.manifest.shadow ? <StatTile label={t("Predicted to fail")} value={formatInt(pack.manifest.shadow.predicted_fail)} note={t("{n} provisional", { n: formatInt(pack.manifest.shadow.predicted_provisional) })} /> : null}
        </dl>
        {pack.manifest.landed?.shadow_match ? <p>{t("Match rate of the prediction: {r}", { r: pack.manifest.landed.shadow_match.match_rate === null ? t("n/a") : formatPct(pack.manifest.landed.shadow_match.match_rate * 100) })}</p> : null}
        {pack.manifest.held_back.length ? <p className="mx-muted">{t("{n} records were held back from this load.", { n: formatInt(pack.manifest.held_back.reduce((a, h) => a + h.records, 0)) })}</p> : null}
      </Card>
      {pack.attachments.length ? <ul className="lb-list" aria-label={t("Attached lists")}>{pack.attachments.map((a) => <li key={a.name}><code className="w4-mono">{a.name}</code> {formatInt(a.bytes)} {t("bytes")}</li>)}</ul> : null}
    </div>
  );
}

function Body({ id }: { id: string }) {
  const q = usePack(id);
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const [result, setResult] = useState<VerifyResult | null>(null);
  const verify = useMutation({ mutationFn: () => verifyPack(id), onSuccess: (r) => { setResult(r); invalidateLoad(qc); }, onError: (e) => toast(errorSentence(e, t("The pack could not be verified.")), "bad") });
  if (q.isLoading) return <Skeleton lines={8} label={t("Loading the evidence pack")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The evidence pack could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const p = q.data;
  const failed = result ? (result.ok ? null : result.checks.filter((c) => !c.ok)) : p.last_verified?.ok === false ? [] : null;
  return (
    <div className="mx-col">
      <h2 className="mx-card-t">{p.edition === "landed" ? t("Evidence after landing") : t("Evidence at handover")}</h2>
      <p className="mx-muted">{p.filename}{p.wave ? `, ${p.wave}` : ""}{p.stage ? `, ${stageName(p.stage)}` : ""}</p>
      <p>
        <Badge tone={failed ? "stop" : "go"}>{failed ? t("Verification failed") : t("Signed")}</Badge>{" "}
        {result ? t("Verified now") : p.last_verified ? t("Last verified {d}", { d: when(p.last_verified.at) }) : t("Not verified yet")}
      </p>
      <Mono label={t("Key fingerprint")} value={p.key_fingerprint} />
      <Mono label={t("Manifest hash")} value={p.manifest_sha256} />
      <Mono label={t("Signature")} value={p.signature} />
      <div className="mx-actions">
        <Button variant="primary" disabled={verify.isPending} title={verify.isPending ? t("Working…") : undefined} onClick={() => verify.mutate()}>{t("Verify now")}</Button>
        <Button variant="secondary" disabled={!can("export")} title={can("export") ? undefined : roleReason("export")} onClick={() => void downloadPack(id, p.filename ?? "load_file").catch((e) => toast(errorSentence(e, t("The pack could not be downloaded.")), "bad"))}>{t("Download")}</Button>
      </div>
      <p className="mx-muted">{t("The signature shows the pack was not changed after it was signed by anyone without this system's signing key. Record the key fingerprint somewhere outside this system.")}</p>
      {failed ? (
        <ErrorState heading={failed.length ? t("Verification failed: {checks}", { checks: failed.map((c) => checkText(c.name)).join("; ") }) : t("The last verification failed. Verify now to see which check.")}
          body={failed.map((c) => c.detail).filter(Boolean).join(" ") || undefined} retryLabel={t("Verify now")} onRetry={() => verify.mutate()} />
      ) : <Verified pack={p} result={result} />}
    </div>
  );
}

export function EvidenceSheet({ pack, onClose }: { pack: PackSummary | null; onClose: () => void }) {
  return (
    <Sheet open={!!pack} onClose={onClose} label={t("Evidence pack")} closeLabel={t("Close")}>
      {pack ? <Body key={pack.id} id={pack.id} /> : null}
    </Sheet>
  );
}
