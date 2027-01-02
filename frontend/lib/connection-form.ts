import { length, oneOf, pattern, required, url, type FormErrors, type Rule, type Schema } from "@/lib/forms";
import type { ExtractionPath, ReadFunction, SncQop, SystemType } from "@/types/api";

/** The pure part of the connect and edit forms (types, auth options, hints, validation, the request bodies), shared by the
 * current interface's dialog and the v2 connection form. */

export const TYPES: { value: SystemType; label: string }[] = [
  { value: "ecc", label: "SAP ECC" },
  { value: "s4hana_onprem", label: "S/4HANA on premise" },
  { value: "ewm", label: "Extended Warehouse Management" },
  { value: "s4hana_cloud", label: "S/4HANA Cloud" },
  { value: "successfactors", label: "SuccessFactors" },
  { value: "concur", label: "Concur" },
  { value: "ariba", label: "Ariba" },
  { value: "btp", label: "BTP" },
  { value: "fieldglass", label: "Fieldglass" },
];
export const ENVIRONMENTS = [{ value: "PRD", label: "Production" }, { value: "QAS", label: "Quality" }, { value: "DEV", label: "Development" }];
export const environmentLabel = (v: string) => ENVIRONMENTS.find((e) => e.value === v)?.label ?? v;
export const RFC_TYPES: readonly SystemType[] = ["ecc", "s4hana_onprem", "ewm"];
/** How an ABAP system's tables are read (sap/extraction_plan.py EXTRACTION_PATHS); odata is S/4HANA on premise only. */
export const EXTRACTION_PATHS = ["table_reader", "odp", "auto", "odata"] as const;
export const pathsFor = (type: SystemType): readonly string[] => (type === "s4hana_onprem" ? EXTRACTION_PATHS : EXTRACTION_PATHS.filter((p) => p !== "odata"));
/** The table readers of sap/rfc.py; "" keeps the deployment's default. */
export const READ_FUNCTIONS = ["", "RFC_READ_TABLE", "/BODS/RFC_READ_TABLE2", "BBP_RFC_READ_TABLE", "auto"] as const;
/** Cloud types whose OAuth flow has no default token endpoint (sap/s4hana_cloud.py, sap/btp.py, sap/ariba.py). */
/** SNC quality of protection (pyrfc snc_qop); "" keeps the SAP default. */
export const SNC_QOPS = ["", "1", "2", "3", "8", "9"] as const;
/** A SAProuter string of /H/host[/S/port] hops, as api/routes/systems.py _SAPROUTER_RE accepts it; /W/ passwords are refused. */
export const SAPROUTER_RE = /^(\/H\/[^/\s]+(\/S\/[^/\s]+)?)+(\/H\/)?\/?$/i;
export const NEEDS_TOKEN_URL: readonly SystemType[] = ["s4hana_cloud", "btp", "ariba"];

/**
 * The auth types each cloud connector accepts (sap/*.py `connect`). SuccessFactors issues OAuth tokens only for the SAML
 * bearer grant (sap/successfactors.py): the assertion is signed by Meridian with the OAuth client's X.509 key, or by SF's
 * /oauth/idp; Basic (user@company ID and password) still works but SAP is retiring it on the SF APIs. Every other cloud
 * type is OAuth client credentials, Ariba with an API key beside it. RFC systems are always "rfc".
 */
const OAUTH = { value: "oauth2_client_credentials", label: "OAuth client credentials" };
const SAML = { value: "oauth2_saml", label: "OAuth SAML bearer (X.509 key)" };
const SAML_IDP = { value: "oauth2_saml_idp", label: "OAuth SAML bearer, signed by SuccessFactors /oauth/idp" };
const BASIC = { value: "basic", label: "User and password (being retired by SAP)" };
export const SAML_AUTHS: readonly string[] = [SAML.value, SAML_IDP.value];
export function authOptions(type: SystemType): { value: string; label: string }[] {
  if (RFC_TYPES.includes(type)) return [{ value: "rfc", label: "RFC user and password" }];
  return type === "successfactors" ? [SAML, SAML_IDP, BASIC] : [OAUTH];
}
/** A SuccessFactors data centre API host on https, as sap/successfactors.py normalise_base_url accepts it (any path is
 * dropped on the server). SAP lists the hosts under "List of SAP SuccessFactors API Servers" (KBA 2215682). */
export const SF_HOST_RE = /^(https:\/\/)?([a-z0-9-]+\.)+(successfactors|sapsf)\.(com|eu|cn)(:\d+)?(\/.*)?$/i;
export const defaultAuth = (type: SystemType): string => authOptions(type)[0]!.value;
/** The stored auth type when this type accepts it, else the type's default. */
export const authFor = (type: SystemType, stored: string | null | undefined): string =>
  authOptions(type).some((o) => o.value === stored) ? (stored as string) : defaultAuth(type);

/** One line under each SAP field, the same in the connect dialog and the edit form. */
export const HINT = {
  host: "Host name or IP of the application server, for example sap-ecc.internal",
  client: "3 digits, for example 100",
  sysnr: "2 digits, for example 00",
  username: "Leave empty to use the deployment's default RFC user",
  basic_username: "The API user; Meridian signs in as user@company ID",
  base_url: "The tenant's API root, for example https://my123456.s4hana.cloud.sap",
  token_url: "The XSUAA /oauth/token endpoint",
  company_id: "The SuccessFactors company ID",
  realm: "The Ariba realm, for example mycompany-T",
  client_id: "OAuth client ID from the service key",
  sf_base_url: "The data centre's API server, for example https://api2.successfactors.eu",
  sf_client_id: "The API key of the OAuth client registered in SuccessFactors",
  saml_user: "The SuccessFactors user ID the API reads as",
  private_key: "The PEM private key of the X.509 certificate registered for the OAuth client",
  api_key: "The application key from the Ariba developer portal",
};
export const TOKEN_HINT: Partial<Record<SystemType, string>> = {
  successfactors: "Leave empty to use the data centre's /oauth/token",
  concur: "Leave empty to use Concur's default token endpoint",
  ariba: "The Ariba OAuth endpoint, for example https://api.ariba.com/v2/oauth/token",
};

export const EMPTY = {
  name: "", system_type: "ecc", environment: "DEV", auth_type: "rfc",
  host: "", client: "", sysnr: "", username: "", password: "",
  base_url: "", token_url: "", company_id: "", client_id: "", client_secret: "", api_key: "", private_key: "",
  extraction_path: "table_reader", read_function: "",
  /** RFC only. snc_mode is "1" when Secure Network Communications is on, else "". */
  saprouter: "", snc_mode: "", snc_partnername: "", snc_qop: "", snc_myname: "",
};
export type ConnectionValues = typeof EMPTY;
export type Key = keyof ConnectionValues;

/** The fields a connection test reads; a change to any of them makes an earlier test result stale. */
export const CONNECTION_KEYS: readonly Key[] = [
  "system_type", "auth_type", "host", "client", "sysnr", "username", "password",
  "base_url", "token_url", "company_id", "client_id", "client_secret", "api_key", "private_key",
  "saprouter", "snc_mode", "snc_partnername", "snc_qop", "snc_myname",
];
export const connectionKey = (v: ConnectionValues): string => JSON.stringify(CONNECTION_KEYS.map((k) => v[k].trim()));

/** How each field is named in the "to test, complete ..." hint. */
const FIELD_NAMES: Partial<Record<Key, string>> = {
  host: "the host", client: "the client", sysnr: "the instance number", username: "the user", password: "the password",
  saprouter: "the router string", snc_partnername: "the SNC partner name", snc_qop: "the protection level", base_url: "the base URL", token_url: "the token URL", company_id: "the company ID", client_id: "the client ID", client_secret: "the client secret", api_key: "the API key", private_key: "the private key",
};

/**
 * Validation by connection kind: RFC systems need host, client, instance and password; cloud systems a base URL and
 * the secrets of their auth type. `secretsOptional` (the edit form) lets a secret stay empty: the stored one is kept.
 */
/** `odataPath`: an S/4HANA on premise system read through its Gateway, which then needs the Gateway base URL. */
/** `snc`: Secure Network Communications is on, which needs the partner name. */
export function schemaFor(type: SystemType, auth: string, { secretsOptional = false, odataPath = false, snc = false } = {}): Schema<ConnectionValues> {
    const secret = (message: string): Rule | undefined => (secretsOptional ? undefined : required(message));
  const common: Schema<ConnectionValues> = {
    name: [required("Enter a system name"), length(1, 100, "Use up to 100 characters")],
    system_type: oneOf(TYPES.map((t) => t.value)),
    environment: oneOf(ENVIRONMENTS.map((e) => e.value)),
  };
  if (RFC_TYPES.includes(type)) {
    return {
      ...common,
      extraction_path: oneOf([...pathsFor(type)]),
      read_function: oneOf([...READ_FUNCTIONS]),
      base_url: odataPath ? [required("Enter the Gateway base URL"), url()] : url(),
      host: [required("Enter the host name"), length(1, 255)],
      client: [required("Enter the 3-digit client"), pattern(/^\d{3}$/, "Enter a 3-digit client")],
      sysnr: [required("Enter the 2-digit instance number"), pattern(/^\d{2}$/, "Enter a 2-digit instance number")],
      password: secret("Enter the password"),
      saprouter: (value) => {
        const s = value.trim();
        if (!s) return undefined;
        if (/\/[WP]\//i.test(s)) return "Leave the password out of the router string";
        return SAPROUTER_RE.test(s) ? undefined : "Enter hops as /H/host/S/port";
      },
      snc_qop: oneOf([...SNC_QOPS]),
      ...(snc ? { snc_partnername: required("Enter the SNC partner name, for example p:CN=ECC, O=Company") } : {}),
    };
  }
  const basic = auth === "basic";
  const sf = type === "successfactors";
  const sfHost: Rule = (value) => (!value.trim() || SF_HOST_RE.test(value.trim()) ? undefined : "Enter a SuccessFactors API host on https, for example https://api2.successfactors.eu");
  if (sf && SAML_AUTHS.includes(auth)) {
    return {
      ...common,
      auth_type: oneOf(authOptions(type).map((o) => o.value)),
      base_url: [required("Enter the base URL"), sfHost],
      token_url: sfHost,
      company_id: required("Enter the company ID"),
      username: required("Enter the API user ID"),
      client_id: secret("Enter the client ID"),
      private_key: secret("Enter the private key"),
    };
  }
  return {
    ...common,
    auth_type: oneOf(authOptions(type).map((o) => o.value)),
    base_url: [required("Enter the base URL"), sf ? sfHost : url()],
    token_url: !basic && NEEDS_TOKEN_URL.includes(type) ? [required("Enter the token URL"), url()] : url(),
    company_id: type === "successfactors" ? required("Enter the company ID") : type === "ariba" ? required("Enter the realm") : undefined,
    ...(basic
      ? { username: required("Enter the user"), password: secret("Enter the password") }
      : { client_id: secret("Enter the client ID"), client_secret: secret("Enter the client secret") }),
    ...(type === "ariba" ? { api_key: secret("Enter the API key") } : {}),
  };
}

/** Why Test connection is disabled, as one line: the connection fields still missing or invalid. Null when it can run. */
export function testBlockedHint(errors: FormErrors<ConnectionValues>, type: SystemType): string | null {
  const name = (k: Key) => (k === "company_id" && type === "ariba" ? "the realm" : FIELD_NAMES[k] ?? k);
  const missing = CONNECTION_KEYS.filter((k) => errors[k]).map(name);
  if (!missing.length) return null;
  const list = missing.length === 1 ? missing[0] : `${missing.slice(0, -1).join(", ")} and ${missing[missing.length - 1]}`;
  return `To test, complete ${list}`;
}

/** The connection part of a register, update or test body, with only the secrets that were typed. */
export function connectionOf(v: ConnectionValues): {
  connection: { host?: string; client?: string; sysnr?: string; username?: string; base_url?: string; token_url?: string; company_id?: string; auth_type: string; extraction_path?: ExtractionPath; read_function?: ReadFunction;
    saprouter?: string; snc_mode?: boolean; snc_partnername?: string; snc_qop?: SncQop; snc_myname?: string };
  credentials: Record<string, string>;
} {
  const type = v.system_type as SystemType;
  const typed = (keys: readonly Key[]) => Object.fromEntries(keys.filter((k) => v[k]).map((k) => [k, v[k]]));
  const username = v.username.trim();
  if (RFC_TYPES.includes(type)) {
    return {
      connection: {
        host: v.host.trim(), client: v.client.trim(), sysnr: v.sysnr.trim(), auth_type: "rfc", ...(username ? { username } : {}),
        extraction_path: (pathsFor(type).includes(v.extraction_path) ? v.extraction_path : "table_reader") as ExtractionPath,
        ...(v.read_function ? { read_function: v.read_function as ReadFunction } : {}),
        ...(type === "s4hana_onprem" && v.base_url.trim() ? { base_url: v.base_url.trim() } : {}),
        saprouter: v.saprouter.trim(), snc_mode: v.snc_mode === "1",
        snc_partnername: v.snc_mode === "1" ? v.snc_partnername.trim() : "",
        snc_qop: (v.snc_mode === "1" ? v.snc_qop : "") as SncQop,
        snc_myname: v.snc_mode === "1" ? v.snc_myname.trim() : "",
      },
      credentials: typed(["password"]),
    };
  }
  const auth = authFor(type, v.auth_type);
  const basic = auth === "basic";
  const saml = SAML_AUTHS.includes(auth);
  return {
    connection: {
      base_url: v.base_url.trim(), auth_type: auth,
      ...(!basic && v.token_url.trim() ? { token_url: v.token_url.trim() } : {}),
      ...(v.company_id.trim() ? { company_id: v.company_id.trim() } : {}),
      ...((basic || saml) && username ? { username } : {}),
    },
    credentials: typed(basic ? ["password"] : saml ? ["client_id", "private_key"] : type === "ariba" ? ["client_id", "client_secret", "api_key"] : ["client_id", "client_secret"]),
  };
}

