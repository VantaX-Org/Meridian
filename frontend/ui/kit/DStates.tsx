"use client";
import { useEffect, useState, type ReactNode } from "react";
import { t } from "@/lib/v2/i18n";
import { EmptyState, ErrorState, Skeleton } from "./states";

const Btn = ({ onClick, children, variant = "secondary" }: { onClick?: () => void; children: ReactNode; variant?: "primary" | "secondary" }) => (
  <button type="button" className="mx-btn" data-variant={variant} onClick={onClick}>{children}</button>
);

/** 1. Nothing pulled yet. */
export const NothingPulled = ({ object, onPull }: { object: string; onPull: () => void }) => (
  <EmptyState heading={t("Nothing pulled yet for {object}.", { object })} body={t("Pull it from SAP to see its score and findings.")} action={<Btn variant="primary" onClick={onPull}>{t("Pull from SAP")}</Btn>} />
);

/** 2. Queue clear. */
export const QueueClear = ({ onAll }: { onAll: () => void }) => (
  <EmptyState heading={t("Your queue is clear.")} body={t("Nothing is waiting for you right now.")} action={<Btn onClick={onAll}>{t("See all findings")}</Btn>} />
);

/** 3. No findings match the filters. */
export const NoMatch = ({ onClear }: { onClear: () => void }) => (
  <EmptyState heading={t("No findings match these filters.")} action={<Btn onClick={onClear}>{t("Clear filters")}</Btn>} />
);

/** 4. Loading skeleton, drawn only once the wait passes 300 ms so quick loads never flash. */
export function DelayedSkeleton({ lines = 4, label, delayMs = 300 }: { lines?: number; label?: string; delayMs?: number }) {
  const [show, setShow] = useState(false);
  useEffect(() => { const id = setTimeout(() => setShow(true), delayMs); return () => clearTimeout(id); }, [delayMs]);
  return show ? <Skeleton lines={lines} label={label ?? t("Loading")} /> : null;
}

/** 5. Long job progress with a way out. */
export const PullProgress = ({ object, done, total, onStop }: { object: string; done: number; total?: number | null; onStop: () => void }) => (
  <div className="mx-state" role="status">
    <p className="mx-state-h">{total ? t("Pulling {object}: {done} of {total} rows.", { object, done, total }) : `${object}: ${t("{n} rows so far", { n: done })}`}</p>
    <progress className="mx-progress" max={total || undefined} value={total ? done : undefined} aria-label={t("Pull progress")} />
    <Btn onClick={onStop}>{t("Stop the pull")}</Btn>
  </div>
);

/** 6. Stale data: shown above the data it describes. */
export const StaleData = ({ age, onRefresh }: { age: string; onRefresh: () => void }) => (
  <div className="mx-state" role="status" data-tone="stale">
    <p className="mx-state-h">{t("This data is {age} old.", { age })}</p>
    <Btn onClick={onRefresh}>{t("Refresh now")}</Btn>
  </div>
);

/** 7. SAP unreachable: names the system and the fix. */
export const SapUnreachable = ({ system, onRetry }: { system: string; onRetry: () => void }) => (
  <ErrorState heading={t("Could not reach {system}.", { system })} body={t("Check the connection details and that the system is up, then try again.")} retryLabel={t("Try again")} onRetry={onRetry} />
);

/** 8. Some rows could not be imported. */
export const RowsRejected = ({ bad, total, onDownload }: { bad: number; total: number; onDownload: () => void }) => (
  <div className="mx-state" role="alert" data-tone="error">
    <p className="mx-state-h">{t("{bad} of {total} rows could not be imported.", { bad, total })}</p>
    <p className="mx-muted">{t("The other rows were imported. Fix the rejected rows and import them again.")}</p>
    <Btn onClick={onDownload}>{t("Download the rejected rows")}</Btn>
  </div>
);

/** 9. Object not assigned to the signed-in user. */
export const NotAssigned = ({ object, onBack }: { object: string; onBack: () => void }) => (
  <EmptyState heading={t("{object} is not assigned to you.", { object })} body={t("Ask an admin to assign it, or open one of your own objects.")} action={<Btn onClick={onBack}>{t("Back to my objects")}</Btn>} />
);
