import type { CellStatus } from "@/lib/api/academy-admin";
import { statusWord } from "@/lib/api/academy-admin";

export { statusWord };
export type Tone = "go" | "watch" | "stop" | "info" | "neutral";
export const STATUS_TONE: Record<CellStatus, Tone> = { passed: "go", overdue: "stop", failed: "stop", in_progress: "info", not_started: "neutral" };

/** The default learning path per role (ACADEMY-SPEC 1.2). The first two courses are common to every role. */
export const DEFAULT_PATHS: [string, string[]][] = [
  ["platform_admin", ["MER-101", "MER-102", "ADM-290", "ADM-291"]],
  ["programme_lead", ["MER-101", "MER-102", "LEAD-240", "MIG-300"]],
  ["data_steward", ["MER-101", "MER-102", "STW-201", "STW-202", "STW-203"]],
  ["data_owner", ["MER-101", "MER-102", "OWN-230"]],
  ["analyst", ["MER-101", "MER-102", "ANA-250"]],
  ["sap_basis", ["MER-101", "MER-102", "BAS-270"]],
  ["auditor", ["MER-101", "MER-102", "AUD-280"]],
  ["viewer", ["MER-101", "MER-102", "VWR-110"]],
  ["process_analyst", ["MER-101", "MER-102", "PRO-260"]],
  ["data_enhancer", ["MER-101", "MER-102", "ENH-210"]],
  ["data_capturer", ["MER-101", "MER-102", "CAP-220"]],
  ["ai_reviewer", ["MER-101", "MER-102", "STW-202"]],
];
