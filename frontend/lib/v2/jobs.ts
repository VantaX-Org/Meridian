import { labelOf } from "@/lib/format";
import type { Job, JobKind, JobTable } from "@/types/jobs";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";

/** Present participle, for the job line: "Extracting Material master 42%". */
const DOING: Record<JobKind, string> = {
  get extraction() { return t("Extracting"); },
  get config_sync() { return t("Loading configuration of"); },
  get config_load() { return t("Loading configuration of"); },
  get analysis() { return t("Analysing"); },
  get upload() { return t("Checking the upload of"); },
  get simulation() { return t("Simulating fixes for"); },
  get process_discovery() { return t("Discovering processes in"); },
  get export() { return t("Exporting"); },
};

/** Noun, for tables and the inspector title. */
export const JOB_KIND_LABEL: Record<JobKind, string> = {
  get extraction() { return t("Extraction"); },
  get config_sync() { return t("Configuration sync"); },
  get config_load() { return t("Configuration load"); },
  get analysis() { return t("Analysis"); },
  get upload() { return t("Upload"); },
  get simulation() { return t("Simulation"); },
  get process_discovery() { return t("Process discovery"); },
  get export() { return t("Export"); },
};

export const JOB_STATUS_LABEL: Record<Job["status"], string> = { get queued() { return t("Queued"); }, get running() { return t("Running"); }, get completed() { return t("Done"); }, get failed() { return t("Failed"); }, get cancelled() { return t("Cancelled"); } };

/** What the job works on: the object when it names one, several objects counted, else its own label. */
export function jobObject(job: Job): string {
  const mods = job.modules ?? [];
  if (mods.length === 1) return labelText(mods[0]);
  if (mods.length === 2 || mods.length === 3) return mods.map(labelOf).join(", ");
  if (mods.length > 3) return t("{modsCount} objects", { modsCount: mods.length });
  const stripped = job.label.replace(/^[A-Za-z ]+\|\s*/, "");
  return stripped || job.label;
}

/** "Extracting Material master", the words of the job line without the percent. */
export function jobDoing(job: Job): string {
  return `${DOING[job.kind] ?? t("Running")} ${jobObject(job)}`;
}

/** Seconds a job took (or has taken so far), or null when it has not started. */
export function jobSeconds(job: Job, nowSeconds = Math.floor(Date.now() / 1000)): number | null {
  if (!job.started_at) return null;
  return Math.max(0, Math.round((job.finished_at ?? nowSeconds) - job.started_at));
}

/** The first sentence of an error, kept short enough for one line. */
export function firstSentence(text: string | null | undefined, max = 120): string {
  if (!text) return "";
  const one = text.split(/(?<=[.!?])\s/)[0].trim();
  return one.length > max ? `${one.slice(0, max - 1).trimEnd()}…` : one;
}

/** The permission the retry route asks for, by kind (api/routes/jobs.py RETRY). */
export function retryPermission(kind: JobKind): string {
  return kind === "analysis" ? "analyse" : kind === "process_discovery" ? "run_process_discovery" : "trigger_sync";
}

/** Failed jobs worth a line in the status strip: the newest failure per system that no later success replaced, no later retry is working on, and no later failure or cancel superseded. */
export function openFailures(jobs: readonly Job[]): Job[] {
  const failed = jobs.filter((j) => j.status === "failed");
  return failed
    .filter((f) => !jobs.some((j) => j.id !== f.id && j.system_id === f.system_id && j.kind === f.kind && (
      j.status === "completed" ? (j.finished_at ?? 0) > (f.finished_at ?? f.started_at)
        : j.started_at > f.started_at)))
    .sort((a, b) => (b.finished_at ?? b.started_at) - (a.finished_at ?? a.started_at));
}

/** A failure older than this leaves the strip under the nav; it stays in the jobs list, the inbox and on the system's row. */
export const STRIP_WINDOW_SECONDS = 24 * 60 * 60;

/** The failure for the strip under the nav: the newest open failure of the last 24 hours that this person has not dismissed. */
export function stripFailure(jobs: readonly Job[], dismissed: readonly string[], nowSeconds = Math.floor(Date.now() / 1000)): Job | undefined {
  return openFailures(jobs).find((j) => !dismissed.includes(j.id) && (j.finished_at ?? j.started_at) >= nowSeconds - STRIP_WINDOW_SECONDS);
}

/** The reason a job failed in plain words: refused sign-ins, missing authorisations and timeouts say what to do; never a raw HTTP code. */
export function plainFailure(error: string | null | undefined): string {
  if (!error) return "";
  if (/\b401\b|refused credentials|unauthori[sz]ed|invalid_client|invalid credentials/i.test(error)) return t("The system refused the sign-in. Update the credentials in the system settings.");
  if (/\b403\b|forbidden|no authori[sz]ation|not authori[sz]ed/i.test(error)) return t("The SAP user has no authorisation for this data. Ask SAP Basis to extend its role.");
  if (/timed? ?out|\b504\b|\b408\b/i.test(error)) return t("The system did not answer in time. Try again, or pull fewer objects at once.");
  return firstSentence(error.replace(/\s*\(?HTTP \d{3}\)?/gi, "").replace(/\s+\./g, "."));
}

/** How one table of an extraction was read, as the job line and the Basis home say it. */
export function readPathLabel(table: JobTable): string {
  if (table.path === "odp") return table.provider ? t("ODP, {provider}", { provider: table.provider }) : t("ODP");
  if (table.path === "odata") return t("OData");
  if (table.path === "table_reader") return t("Table reader");
  return "—";
}

/** The tables of an extraction job by the path they were read through, for a one-line summary. */
export function readPathSummary(job: Job): string | null {
  const odp = job.tables.filter((x) => x.path === "odp").map((x) => x.table);
  const odata = job.tables.filter((x) => x.path === "odata").length;
  const reader = job.tables.filter((x) => x.path === "table_reader").length;
  const parts = [
    odp.length ? t("ODP: {tables}", { tables: odp.join(", ") }) : null,
    odata ? t("{count} through OData", { count: odata }) : null,
    reader ? t("{count} with the table reader", { count: reader }) : null,
  ].filter((p): p is string => p !== null);
  return parts.length ? parts.join("; ") : null;
}
