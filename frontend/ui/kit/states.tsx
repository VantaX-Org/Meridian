import type { ReactNode } from "react";
import { t } from "@/lib/v2/i18n";
import { RailIcon } from "./RailIcon";

const Tile = ({ icon }: { icon: string }) => <span className="mx-state-i"><RailIcon name={icon} size={20} /></span>;

/** An empty cell value: says what is missing in muted ink, never a bare n/a or None. */
export const Blank = ({ children }: { children: ReactNode }) => <span className="mx-muted" data-blank="">{children}</span>;

/** One sentence, one action, an icon tile and no illustration. */
export function EmptyState({ heading, body, action, icon = "inbox" }: { heading: string; body?: string; action?: ReactNode; icon?: string }) {
  return (
    <div className="mx-state" role="status" data-tone="empty">
      <Tile icon={icon} />
      <p className="mx-state-h">{heading}</p>
      {body ? <p className="mx-muted">{body}</p> : null}
      {action}
    </div>
  );
}

/**
 * A failed request. `request` names it ("Score by run") and builds the heading when none is given. `stale` is the last good
 * data: it stays on screen under the error so a failed refresh never blanks the page.
 */
export function ErrorState({ heading, body, retryLabel, onRetry, request, stale, page }: { heading?: string; body?: string; retryLabel?: string; onRetry?: () => void; request?: string; stale?: ReactNode; page?: boolean }) {
  const H = page ? "h1" : "p";
  const h = heading ?? (request ? t("{name} did not load.", { name: request }) : t("This did not load."));
  return (
    <>
      <div className="mx-state" role="alert" data-tone="error">
        <Tile icon="x" />
        <H className="mx-state-h">{h}</H>
        {body ? <p className="mx-muted">{body}</p> : null}
        {onRetry ? <button type="button" className="mx-btn" data-variant="secondary" onClick={onRetry}>{retryLabel ?? t("Retry")}</button> : null}
      </div>
      {stale ? <div className="mx-stale" data-testid="stale">{stale}</div> : null}
    </>
  );
}

/** The user may not open this. Access is by assignment, so the body says who to ask. */
export function DeniedState({ heading, body, action }: { heading?: string; body?: string; action?: ReactNode }) {
  return (
    <div className="mx-state" role="status" data-tone="denied">
      <Tile icon="lock" />
      <p className="mx-state-h">{heading ?? t("You do not have access to this")}</p>
      <p className="mx-muted">{body ?? t("Access is by assignment. Ask the owner of this object to add you.")}</p>
      {action}
    </div>
  );
}

/** A named wait, for a step that takes longer than a skeleton can cover. */
export function LoadingState({ heading, body }: { heading?: string; body?: string }) {
  return (
    <div className="mx-state" role="status" aria-busy="true" data-tone="loading">
      <Tile icon="clock" />
      <p className="mx-state-h">{heading ?? t("Loading")}</p>
      {body ? <p className="mx-muted">{body}</p> : null}
    </div>
  );
}

export function Skeleton({ lines = 4, label }: { lines?: number; label: string }) {
  return (
    <div role="status" aria-label={label} className="mx-skeleton">
      {Array.from({ length: lines }, (_, i) => <span key={i} className="mx-skel" style={{ inlineSize: `${100 - ((i * 13) % 40)}%` }} />)}
    </div>
  );
}

/** A table header plus rows at the grid row height, so the page does not jump when data arrives. */
export function GridSkeleton({ rows = 8, cols = 4, label }: { rows?: number; cols?: number; label?: string }) {
  return (
    <div role="status" aria-label={label ?? t("Loading")} className="mx-gridskel" style={{ gridTemplateColumns: `repeat(${cols}, 1fr)` }}>
      {Array.from({ length: (rows + 1) * cols }, (_, i) => <span key={i} className="mx-skel" data-head={i < cols ? "" : undefined} />)}
    </div>
  );
}

/** A chart-shaped block. */
export function ChartSkeleton({ height = 96, label }: { height?: number; label?: string }) {
  return <div role="status" aria-label={label ?? t("Loading")} className="mx-chart-skel" style={{ blockSize: height }}><span className="mx-skel" /></div>;
}

/** The score and sentence block at the top of an object page. */
export function HeroSkeleton({ label }: { label?: string }) {
  return (
    <div role="status" aria-label={label ?? t("Loading")} className="mx-heroskel">
      <span className="mx-skel" data-size="title" />
      <span className="mx-skel" data-size="line" />
      <span className="mx-skel" data-size="ruler" />
    </div>
  );
}

/**
 * The route-level placeholder that app/ loading.tsx files show while a page's code and first query load.
 * `object` mirrors an object page (score block, chart, rows); `list` mirrors a list page (lead lines, chart, table).
 */
export function RouteSkeleton({ kind = "list" }: { kind?: "object" | "list" }) {
  return (
    <div aria-busy="true" className="mx-skeleton" data-route-skeleton={kind}>
      {kind === "object" ? <HeroSkeleton label={t("Loading the object")} /> : <Skeleton lines={2} label={t("Loading the page")} />}
      <ChartSkeleton label={t("Loading the chart")} />
      <GridSkeleton rows={6} cols={kind === "object" ? 5 : 4} label={t("Loading the rows")} />
    </div>
  );
}
