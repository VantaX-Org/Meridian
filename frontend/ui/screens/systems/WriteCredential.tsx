"use client";

/**
 * Write credential: the separate SAP user Meridian writes with (api/services/write_credential.py). The connection above
 * is the read credential, for extraction only; every live write (write-back, golden records, change requests, loads,
 * the SuccessFactors move, SQL into the Cockpit's staging schema) logs on with this one, and a system without it is
 * refused every live write. Setting or rotating it asks for a step-up (the client opens the sheet and repeats).
 */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { clearWriteCredential, getWriteCredential, setWriteCredential, testWriteCredential, type WriteCredentialBody, type WriteCredentialState, type WriteSecret } from "@/lib/api/v2/sys";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, ErrorState, Field, Input, Skeleton, Textarea, useToast } from "@/ui/kit";
import { useCan } from "../admin/common";
import { errMsg } from "./shared";

export const writeCredentialKey = (fx: boolean, id: string) => ["v2", "write-credential", fx, id] as const;

const label = (k: WriteSecret): string => ({
  password: t("Password"), client_id: t("Client ID"), client_secret: t("Client secret"), private_key: t("Private key"),
  api_key: t("API key"), staging_password: t("Staging user password"),
})[k];

type Draft = { username: string; staging_user: string } & Record<WriteSecret, string>;
const EMPTY: Draft = { username: "", staging_user: "", password: "", client_id: "", client_secret: "", private_key: "", api_key: "", staging_password: "" };

/** PUT body from the draft: the names as typed, the secrets typed (an empty one keeps the stored value). */
export function bodyOfDraft(d: Draft, st: WriteCredentialState): WriteCredentialBody {
  const body: WriteCredentialBody = { username: d.username.trim() };
  if (st.staging) body.staging_user = d.staging_user.trim();
  for (const k of ["password", "client_id", "client_secret", "private_key", "api_key", "staging_password"] as const) if (d[k]) body[k] = d[k];
  return body;
}

export function WriteCredential({ id, name }: { id: string; name: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const manage = useCan()("manage_systems");
  const q = useQuery({ queryKey: writeCredentialKey(fx, id), queryFn: () => getWriteCredential(id), retry: false });
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);

  const sub = t("The separate SAP user Meridian writes with. The connection above is for extraction only and never writes.");
  if (q.isLoading || q.isError || !q.data) {
    return (
      <div id="write-credential">
        <Card title={t("Write credential")} sub={sub}>
          {q.isLoading ? <Skeleton lines={3} label={t("Loading the write credential")} />
            : <ErrorState heading={t("The write credential could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />}
        </Card>
      </div>
    );
  }
  const st = q.data;
  const refresh = () => qc.invalidateQueries({ queryKey: writeCredentialKey(fx, id) });
  const act = async (key: string, fn: () => Promise<void>) => {
    setBusy(key); setErr(null);
    try { await fn(); } catch (e) { setErr(errMsg(e)); } finally { setBusy(null); }
  };
  const save = () => act("save", async () => {
    if (!draft) return;
    await setWriteCredential(id, bodyOfDraft(draft, st));
    toast(st.set ? t("The write credential of {name} was changed.", { name }) : t("{name} has a write credential now.", { name }), "good");
    setDraft(null); setResult(null);
    await refresh();
  });
  const remove = () => act("remove", async () => {
    await clearWriteCredential(id);
    toast(t("The write credential of {name} was removed. Live writes to it are refused.", { name }), "good");
    setResult(null);
    await refresh();
  });
  const test = () => act("test", async () => {
    const r = await testWriteCredential(id);
    setResult({ ok: r.connected, message: r.message });
  });
  const set = (k: keyof Draft, v: string) => setDraft((d) => ({ ...(d ?? EMPTY), [k]: v }));
  const secrets: WriteSecret[] = [...st.needed, ...(draft && draft.staging_user.trim() ? ["staging_password" as const] : [])];
  const kept = st.set ? t("Leave empty to keep the stored secret") : undefined;
  const waiting = busy !== null ? t("Wait for the last action to finish.") : undefined;

  const state = <Badge tone={st.set ? "go" : "watch"}>{st.set ? t("Set") : t("Not set")}</Badge>;
  return (
    <div id="write-credential">
      <Card title={t("Write credential")} sub={sub} action={state}>
        <div className="mx-col">
          {st.set ? (
            <dl className="mx-col">
              {st.username ? <div><dt className="mx-cap">{t("Write user")}</dt><dd className="mx-code">{st.username}</dd></div> : null}
              {st.staging_user ? <div><dt className="mx-cap">{t("Staging write user")}</dt><dd className="mx-code">{st.staging_user}</dd></div> : null}
              <div><dt className="mx-cap">{t("Stored secrets")}</dt><dd>{st.stored.map(label).join(", ") || t("none")}</dd></div>
              {st.rotated_at ? <div><dt className="mx-cap">{t("Last set")}</dt><dd>{st.set_by ? t("{when} by {who}", { when: formatDate(st.rotated_at, "datetime"), who: st.set_by }) : formatDate(st.rotated_at, "datetime")}</dd></div> : null}
            </dl>
          ) : (
            <p>{t("Every live write to {name} is refused until a person who manages systems sets it: write-back, golden records, change requests, loads and moves.", { name })}</p>
          )}
          <ul className="sy-prod-list">
            <li>{t("Give it the write and load roles of the authorisation templates; the extraction user keeps the read role only.")}</li>
            <li>{t("It must be a different user, or OAuth client, from the extraction one.")}</li>
            <li>{t("A new write user name voids the approvals given before; a new password does not.")}</li>
          </ul>
          {!manage ? <p className="mx-muted">{t("Only a person who manages systems can set or remove it.")}</p> : null}
          {result ? <p role="status">{result.ok ? t("The write user signed on.") : t("The write user could not sign on.")} {result.message}</p> : null}
          {err ? <p className="mx-error" role="alert">{err}</p> : null}
          {manage && draft ? (
            <form className="mx-col" onSubmit={(e) => { e.preventDefault(); void save(); }} aria-label={t("Write credential of {name}", { name })}>
              {st.needs_username ? (
                <Field label={t("Write user")} hint={st.read_username ? t("Not the extraction user {user}", { user: st.read_username }) : undefined}>
                  <Input value={draft.username} autoComplete="off" required onChange={(e) => set("username", e.target.value)} />
                </Field>
              ) : null}
              {secrets.map((k) => (
                <Field key={k} label={label(k)} hint={kept}>
                  {k === "private_key"
                    ? <Textarea mono rows={4} value={draft[k]} autoComplete="off" spellCheck={false} onChange={(e) => set(k, e.target.value)} />
                    : <Input type="password" value={draft[k]} autoComplete="new-password" placeholder={st.set ? "********" : undefined} onChange={(e) => set(k, e.target.value)} />}
                </Field>
              ))}
              {st.staging ? (
                <Field label={t("Staging write user")} hint={t("The database user that fills the Migration Cockpit's staging tables; not the one dry runs read with. Leave empty for none.")}>
                  <Input value={draft.staging_user} autoComplete="off" onChange={(e) => set("staging_user", e.target.value)} />
                </Field>
              ) : null}
              <p className="mx-muted">{t("Saving asks you to confirm it is you. The change is recorded in the audit log; the secrets are never shown again.")}</p>
              <div className="mx-row">
                <Button variant="primary" type="submit" disabled={busy !== null} title={waiting}>{busy === "save" ? t("Saving") : t("Save write credential")}</Button>
                <Button variant="ghost" onClick={() => { setDraft(null); setErr(null); }}>{t("Cancel")}</Button>
              </div>
            </form>
          ) : manage ? (
            <div className="mx-row">
              <Button variant="secondary" disabled={busy !== null} title={waiting}
                onClick={() => setDraft({ ...EMPTY, username: st.username ?? "", staging_user: st.staging_user ?? "" })}>
                {st.set ? t("Change or rotate") : t("Set write credential")}
              </Button>
              {st.set ? <Button variant="ghost" disabled={busy !== null} title={waiting} onClick={() => void test()}>{busy === "test" ? t("Testing") : t("Test sign-on")}</Button> : null}
              {st.set ? <Button variant="ghost" disabled={busy !== null} title={waiting} onClick={() => void remove()}>{busy === "remove" ? t("Removing") : t("Remove")}</Button> : null}
            </div>
          ) : null}
        </div>
      </Card>
    </div>
  );
}
