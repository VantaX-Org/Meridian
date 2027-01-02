import apiClient from "./client";

export interface LicenceFeatures {
  ask_meridian: boolean;
  export_reports: boolean;
  run_sync: boolean;
  field_mapping_self_service: boolean;
  max_users: number;
}

export interface LlmConfig {
  tier: 1 | 2 | 3;
  model: string;
  notes: string;
}

/** The offline grace (GET /licence while the licence service cannot be reached): the last signed licence is
 * honoured for grace_days after it was signed. Null or absent when the licence service answered. */
export interface OfflineGrace {
  active: boolean;
  signed_at: string;
  ends_at: string;
  days_left: number;
  grace_days: number;
}

export interface LicenceManifest {
  valid: boolean | null;
  status: string;
  tenant_id?: string;
  company_name?: string;
  tier?: "starter" | "professional" | "enterprise";
  expiry_date?: string;
  days_remaining?: number;
  /** Active users of this tenant, and the seats the licence grants (max_users), from GET /licence. */
  seats_used?: number;
  seats?: number | null;
  enabled_modules: string[];
  enabled_menu_items: string[];
  features: LicenceFeatures;
  llm_config?: LlmConfig;
  last_validated?: string;
  /** Newest platform version known to the licence server, if any. */
  latest_version?: string;
  /** Release notes for `latest_version`, if any. */
  release_notes?: string;
  /** Set while the licence service is unreachable and the last signed licence is honoured (status "offline_grace"). */
  offline_grace?: OfflineGrace | null;
}

const DEFAULT_MANIFEST: LicenceManifest = {
  valid: null,
  status: "checking",
  enabled_modules: ["*"],
  // Must stay in sync with DEFAULT_MENU_ITEMS in
  // cloudflare/licence-worker/src/index.ts and ALL_MENU_ITEMS in the admin
  // portal's TenantDetailClient.tsx.
  enabled_menu_items: [
    "dashboard", "findings", "versions", "analytics", "import", "sync",
    "reports", "stewardship", "contracts", "ask_meridian", "export",
    "user_management", "rules_engine", "settings", "field_mapping", "licence",
  ],
  features: {
    ask_meridian: true,
    export_reports: true,
    run_sync: true,
    field_mapping_self_service: false,
    max_users: 20,
  },
};

export async function getLicenceManifest(): Promise<LicenceManifest> {
  try {
    const resp = await apiClient.get<LicenceManifest>("/api/v1/licence");
    return resp.data;
  } catch {
    return DEFAULT_MANIFEST;
  }
}

/** The public licence status (no sign-in): valid, status, expiry and the tenant id. The licence-needed page uses it. */
export type LicenceStatus = Pick<LicenceManifest, "valid" | "status" | "expiry_date" | "days_remaining" | "tenant_id" | "offline_grace">;

export async function getLicenceStatus(): Promise<LicenceStatus | null> {
  try {
    const resp = await apiClient.get<LicenceStatus>("/api/v1/licence/status");
    return resp.data;
  } catch {
    return null;
  }
}

/** Check the licence with Meridian HQ now (licence admins). Rejects with the server's message when HQ is unreachable. */
export async function validateLicence(): Promise<LicenceManifest> {
  const { data } = await apiClient.post<LicenceManifest>("/api/v1/licence/validate");
  return data;
}

export { DEFAULT_MANIFEST };
