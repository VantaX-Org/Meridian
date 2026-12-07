import { t, type MessageKey } from "./i18n";
import { labelText } from "./labels";

/** The six status tones of DESIGN.md "Status vocabulary". Each renders with an icon and a word, never colour alone. */
export type StatusTone = "go" | "watch" | "stop" | "info" | "neutral" | "aletheia";

/**
 * Every status value the API returns, mapped to its tone and its word. A value the API adds later reads as its
 * humanised label in the neutral tone until it is added here (status.test.ts lists the known unions).
 */
export const STATUS: Readonly<Record<string, readonly [StatusTone, MessageKey]>> = {
  // go
  go: ["go", "Go"], green: ["go", "Healthy"], ok: ["go", "Healthy"], healthy: ["go", "Healthy"], passing: ["go", "Passing"], // i18n-ignore: MessageKey, translated in statusOf
  passed: ["go", "Passed"], pass: ["go", "Passed"], approved: ["go", "Approved"], active: ["go", "Active"], checked: ["go", "Checked"], // i18n-ignore: MessageKey, translated in statusOf
  computed: ["go", "Computed"], completed: ["go", "Completed"], complete: ["go", "Complete"], done: ["go", "Done"], created: ["go", "Created"], // i18n-ignore: MessageKey, translated in statusOf
  delivered: ["go", "Delivered"], loaded: ["go", "Loaded"], load_ready: ["go", "Ready to load"], ready: ["go", "Ready"], granted: ["go", "Granted"], // i18n-ignore: MessageKey, translated in statusOf
  signed: ["go", "Signed"], resolved: ["go", "Resolved"], improved: ["go", "Improved"], exported: ["go", "Exported"], acknowledged: ["go", "Acknowledged"], // i18n-ignore: MessageKey, translated in statusOf
  sent: ["go", "Sent"], // i18n-ignore: MessageKey, translated in statusOf
  fresh: ["go", "Fresh"], operational: ["go", "Operational"], up: ["go", "Operational"], fixed: ["go", "Fixed"], better: ["go", "Improved"], // i18n-ignore: MessageKey, translated in statusOf
  // watch
  amber: ["watch", "At risk"], warn: ["watch", "Warning"], conditional: ["watch", "Conditional"], degraded: ["watch", "Degraded"], partial: ["watch", "Partial"], // i18n-ignore: MessageKey, translated in statusOf
  blocked: ["stop", "Blocked"], pending_approval: ["watch", "Pending approval"], in_approval: ["watch", "In approval"], submitted: ["watch", "Submitted"], // i18n-ignore: MessageKey, translated in statusOf
  pending: ["watch", "Pending"], retrying: ["watch", "Retrying"], open: ["watch", "Open"], not_converging: ["watch", "Not converging"], projected: ["watch", "Projected"], // i18n-ignore: MessageKey, translated in statusOf
  awaiting_load: ["watch", "Awaiting load"], insufficient: ["watch", "Not enough data"], not_joinable: ["watch", "Not joinable"], stale: ["watch", "Stale"], // i18n-ignore: MessageKey, translated in statusOf
  at_risk: ["watch", "At risk"], "at-risk": ["watch", "At risk"], suspended: ["watch", "Suspended"], invite_expired: ["watch", "Invite expired"], no_backend: ["watch", "Not configured"], // i18n-ignore: MessageKey, translated in statusOf
  expected: ["watch", "Expected"], snoozed: ["watch", "Snoozed"], below_minimum: ["watch", "Under the minimum"], expired: ["watch", "Expired"], // i18n-ignore: MessageKey, translated in statusOf
  // stop
  red: ["stop", "No-go"], no_go: ["stop", "No-go"], fail: ["stop", "Failed"], failed: ["stop", "Failed"], rejected: ["stop", "Rejected"], declined: ["stop", "Declined"], // i18n-ignore: MessageKey, translated in statusOf
  unreachable: ["stop", "Unreachable"], auth_failed: ["stop", "Sign-in failed"], revoked: ["stop", "Revoked"], locked: ["stop", "Locked"], "no-go": ["stop", "No-go"], // i18n-ignore: MessageKey, translated in statusOf
  load_fail: ["stop", "Load failed"], newly_failing: ["stop", "Newly failing"], regressed: ["stop", "Regressed"], worse: ["stop", "Got worse"], down: ["stop", "Down"], // i18n-ignore: MessageKey, translated in statusOf
  // info
  running: ["info", "Running"], queued: ["info", "Queued"], scheduled: ["info", "Scheduled"], processing: ["info", "Processing"], creating: ["info", "Creating"], // i18n-ignore: MessageKey, translated in statusOf
  invited: ["info", "Invited"], // i18n-ignore: MessageKey, translated in statusOf
  issued: ["info", "Issued"], newly_evaluated: ["info", "Newly evaluated"], // i18n-ignore: MessageKey, translated in statusOf
  // neutral
  ended: ["neutral", "Ended"], draft: ["neutral", "Draft"], not_started: ["neutral", "Not started"], archived: ["neutral", "Archived"], inactive: ["neutral", "Inactive"], idle: ["neutral", "Idle"], // i18n-ignore: MessageKey, translated in statusOf
  cancelled: ["neutral", "Cancelled"], unknown: ["neutral", "Unknown"], not_checked: ["neutral", "Not checked"], not_computed: ["neutral", "Not computed"], // i18n-ignore: MessageKey, translated in statusOf
  not_applicable: ["neutral", "Not applicable"], unavailable: ["neutral", "Unavailable"], not_evaluated: ["neutral", "Not evaluated"], unchanged: ["neutral", "Unchanged"], // i18n-ignore: MessageKey, translated in statusOf
  not_tested: ["neutral", "Not tested"], not_run: ["neutral", "Not run"], skipped: ["neutral", "Skipped"], // i18n-ignore: MessageKey, translated in statusOf
  no_trend: ["neutral", "No trend"], not_extracted: ["neutral", "Not extracted"], not_configured: ["neutral", "Not configured"], // i18n-ignore: MessageKey, translated in statusOf
  // aletheia
  suggested: ["aletheia", "Suggested by Aletheia"], // i18n-ignore: MessageKey, translated in statusOf
};

/** A backend status as its tone and word: `<Badge tone={s.tone}>{s.word}</Badge>`. */
export function statusOf(value: string | null | undefined): { tone: StatusTone; word: string } {
  const hit = value ? STATUS[value] : undefined;
  return hit ? { tone: hit[0], word: t(hit[1]) } : { tone: "neutral", word: labelText(value) };
}

/** Props for a status badge: `<Badge {...statusBadge(run.status)} />`. */
export function statusBadge(value: string | null | undefined): { tone: StatusTone; children: string } {
  const s = statusOf(value);
  return { tone: s.tone, children: s.word };
}
