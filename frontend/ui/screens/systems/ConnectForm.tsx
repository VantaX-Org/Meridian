"use client";

import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { t, tx } from "@/lib/v2/i18n";
import { validate } from "@/lib/forms";
import { registerSystem, testDraftConnection, type ConnectionBody } from "@/lib/api/v2/sys";
import {
  authFor, authOptions, connectionOf, EMPTY, ENVIRONMENTS, HINT, NEEDS_TOKEN_URL, RFC_TYPES, SAML_AUTHS, schemaFor, TOKEN_HINT, TYPES,
  type ConnectionValues, type Key,
} from "@/lib/connection-form";
import type { SystemType } from "@/types/api";
import { Button, Card, ErrorState, Field, Input, Select, Textarea, useToast } from "@/ui/kit";
import "./systems.css";
import { errMsg } from "./shared";
import { useCan } from "@/lib/permissions";

/**
 * The connect form shared by the connect wizard (J10) and the first-time setup. The user types every credential; none is
 * prefilled. The password lives in component state only until the system is registered, then it is dropped.
 */
export function ConnectForm({ onConnected }: { onConnected: (s: { id: string; name: string }) => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const may = useCan()("manage_systems");
  const [v, setV] = useState<ConnectionValues>({ ...EMPTY });
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const type = v.system_type as SystemType;
  const rfc = RFC_TYPES.includes(type);
  const auth = authFor(type, v.auth_type);
  const basic = auth === "basic";
  const saml = type === "successfactors" && SAML_AUTHS.includes(auth);
  const errors = useMemo(
    () => validate(schemaFor(type, auth, { odataPath: type === "s4hana_onprem" && v.extraction_path === "odata", snc: v.snc_mode === "1" }), v).errors,
    [type, auth, v],
  );
  const err = (k: Key): string | undefined => (touched && errors[k] ? tx(errors[k] as string) : undefined);
  const set = (k: Key, value: string) => { setV((p) => ({ ...p, [k]: value })); setResult(null); };
  const setType = (value: string) => setV((p) => ({ ...p, system_type: value, auth_type: authFor(value as SystemType, ""), base_url: "", token_url: "", company_id: "" }));
  const valid = Object.keys(errors).length === 0;

  const body = (): ConnectionBody => {
    const { connection, credentials } = connectionOf(v);
    return { name: v.name.trim(), system_type: type, environment: v.environment, ...connection, credentials };
  };
  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key); setError(null);
    try { await fn(); } catch (e) { setError(errMsg(e)); } finally { setBusy(null); }
  };
  const test = () => {
    setTouched(true);
    if (!valid) return;
    void run("test", async () => { const r = await testDraftConnection(body()); setResult({ ok: r.connected, message: r.message }); });
  };
  const register = () => {
    setTouched(true);
    if (!valid) return;
    void run("register", async () => {
      const s = await registerSystem(body());
      setV((p) => ({ ...p, password: "", client_secret: "", api_key: "", private_key: "" }));
      await qc.invalidateQueries({ queryKey: ["v2"] });
      toast(t("System connected."), "good");
      onConnected({ id: s.id, name: s.name });
    });
  };

  return (
    <>
      {error ? <ErrorState heading={t("That did not work")} body={error} /> : null}
      <Card title={t("Connect SAP")} sub={t("Meridian reads from the system and never writes to it. The password goes to the server once and is not shown again.")}>
          <div className="mx-col">
            <Field label={t("System name")} error={err("name")}><Input value={v.name} placeholder={t("ECC Production")} onChange={(e) => set("name", e.target.value)} /></Field>
            <Field label={t("System type")}><Select value={v.system_type} options={TYPES.map((o) => ({ value: o.value, label: tx(o.label) }))} onChange={(e) => setType(e.target.value)} /></Field>
            <Field label={t("Environment")}><Select value={v.environment} options={ENVIRONMENTS.map((o) => ({ value: o.value, label: tx(o.label) }))} onChange={(e) => set("environment", e.target.value)} /></Field>
          </div>
        </Card>
        <Card title={t("Sign-in details")}>
          <div className="mx-col">
            {rfc ? (
              <>
                <Field label={t("Host")} hint={tx(HINT.host)} error={err("host")}><Input value={v.host} placeholder="sap-ecc.example.invalid" onChange={(e) => set("host", e.target.value)} /></Field>
                <Field label={t("Client")} hint={tx(HINT.client)} error={err("client")}><Input value={v.client} inputMode="numeric" placeholder="100" onChange={(e) => set("client", e.target.value)} /></Field>
                <Field label={t("Instance number")} hint={tx(HINT.sysnr)} error={err("sysnr")}><Input value={v.sysnr} inputMode="numeric" placeholder="00" onChange={(e) => set("sysnr", e.target.value)} /></Field>
                <Field label={t("User")} hint={tx(HINT.username)}><Input value={v.username} autoComplete="off" onChange={(e) => set("username", e.target.value)} /></Field>
                <Field label={t("Password")} error={err("password")}><Input type="password" value={v.password} autoComplete="new-password" placeholder="********" onChange={(e) => set("password", e.target.value)} /></Field>
              </>
            ) : (
              <>
                {authOptions(type).length > 1 ? <Field label={t("Sign-in method")}><Select value={auth} options={authOptions(type).map((o) => ({ value: o.value, label: tx(o.label) }))} onChange={(e) => set("auth_type", e.target.value)} /></Field> : null}
                <Field label={t("Base URL")} hint={tx(type === "successfactors" ? HINT.sf_base_url : HINT.base_url)} error={err("base_url")}><Input value={v.base_url} placeholder={type === "successfactors" ? "https://api2.successfactors.eu" : "https://tenant.example.invalid"} onChange={(e) => set("base_url", e.target.value)} /></Field>
                {!basic && (NEEDS_TOKEN_URL.includes(type) || type === "successfactors" || type === "concur" || type === "ariba") ? (
                  <Field label={t("Token URL")} hint={tx(TOKEN_HINT[type] ?? HINT.token_url)} error={err("token_url")}><Input value={v.token_url} placeholder="https://auth.example.invalid/oauth/token" onChange={(e) => set("token_url", e.target.value)} /></Field>
                ) : null}
                {type === "successfactors" || type === "ariba" ? (
                  <Field label={type === "ariba" ? t("Realm") : t("Company ID")} hint={tx(type === "ariba" ? HINT.realm : HINT.company_id)} error={err("company_id")}><Input value={v.company_id} onChange={(e) => set("company_id", e.target.value)} /></Field>
                ) : null}
                {basic ? (
                  <>
                    <Field label={t("User")} hint={tx(HINT.basic_username)} error={err("username")}><Input value={v.username} autoComplete="off" onChange={(e) => set("username", e.target.value)} /></Field>
                    <Field label={t("Password")} error={err("password")}><Input type="password" value={v.password} autoComplete="new-password" placeholder="********" onChange={(e) => set("password", e.target.value)} /></Field>
                  </>
                ) : saml ? (
                  <>
                    <Field label={t("API user ID")} hint={tx(HINT.saml_user)} error={err("username")}><Input value={v.username} autoComplete="off" onChange={(e) => set("username", e.target.value)} /></Field>
                    <Field label={t("Client ID")} hint={tx(HINT.sf_client_id)} error={err("client_id")}><Input value={v.client_id} autoComplete="off" onChange={(e) => set("client_id", e.target.value)} /></Field>
                    <Field label={t("Private key")} hint={tx(HINT.private_key)} error={err("private_key")}><Textarea mono rows={4} value={v.private_key} autoComplete="off" spellCheck={false} onChange={(e) => set("private_key", e.target.value)} /></Field>
                  </>
                ) : (
                  <>
                    <Field label={t("Client ID")} hint={tx(HINT.client_id)} error={err("client_id")}><Input value={v.client_id} autoComplete="off" onChange={(e) => set("client_id", e.target.value)} /></Field>
                    <Field label={t("Client secret")} error={err("client_secret")}><Input type="password" value={v.client_secret} autoComplete="new-password" placeholder="********" onChange={(e) => set("client_secret", e.target.value)} /></Field>
                  </>
                )}
                {type === "ariba" ? <Field label={t("API key")} hint={tx(HINT.api_key)} error={err("api_key")}><Input type="password" value={v.api_key} autoComplete="new-password" placeholder="********" onChange={(e) => set("api_key", e.target.value)} /></Field> : null}
              </>
            )}
            {result ? <p role="status" className="sy-banner" data-tone={result.ok ? "good" : "bad"}>{result.ok ? t("Connected.") : t("Not connected.")} {result.message}</p> : null}
            <div className="mx-links sy-bar">
              <Button variant="secondary" disabled={busy !== null || !may} title={!may ? t("Ask a programme lead for the manage systems permission.") : busy !== null ? t("Wait for the last action to finish.") : undefined} onClick={test}>{busy === "test" ? t("Testing") : t("Test connection")}</Button>
              <Button variant="primary" disabled={busy !== null || !may} title={!may ? t("Ask a programme lead for the manage systems permission.") : busy !== null ? t("Wait for the last action to finish.") : undefined} onClick={register}>{busy === "register" ? t("Connecting") : t("Connect system")}</Button>
            </div>
          </div>
        </Card>
    </>
  );
}
