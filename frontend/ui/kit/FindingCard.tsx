import type { ReactNode } from "react";
import { CitedText, citedPlain } from "./Cite";
import { SeverityPill } from "./SeverityPill";
import type { Severity } from "./SeverityStrip";

/** One finding, in the one shape every finding of the app takes: severity, the check's id and what fails, how far it
 * reaches, and the contract's facts (why it matters, the fix, the source) as labelled lines. Strings arrive translated; a citation token in the title ("[MO] p.180") reads as its source. */
export interface FindingCardProps {
  id: string;
  sev: Severity;
  sevLabel: string;
  title: string;
  /** How far it reaches, in words ("3 of 40 rows fail (92.5% pass)"). */
  reach?: string;
  /** A status beside the severity, for example "Blocks the load". */
  flag?: ReactNode;
  /** Labelled facts in order; an empty value is left out. */
  facts?: { label: string; value: ReactNode }[];
  /** Failing keys: the first ones shown in full, `more` says how many are left. */
  keys?: { label: string; shown: string[]; more?: string };
  action?: ReactNode;
  /** What Meridian knows beyond the finding (root cause, impact, predicted load failure, the fix draft), already in
   * words. Each part that cannot be filled reads as unknown, with the reason, never a guess. */
  intel?: FindingIntelView;
}

export interface FindingIntelView {
  state: "loading" | "error" | "ready";
  /** The section's name, read by assistive technology. */
  label: string;
  loadingLabel?: string;
  errorLabel?: string;
  retry?: { label: string; onRetry: () => void };
  /** One line per part; `unknown` marks a part Meridian could not fill. */
  rows?: { label: string; value: ReactNode; unknown?: boolean }[];
}

function Intel({ v }: { v: FindingIntelView }) {
  if (v.state === "loading") return <section className="mx-finding-i" aria-label={v.label} aria-busy="true"><p className="mx-muted" role="status">{v.loadingLabel}</p></section>;
  if (v.state === "error") {
    return (
      <section className="mx-finding-i" aria-label={v.label}>
        <p role="alert" className="mx-muted">{v.errorLabel}{v.retry ? <> <button type="button" className="mx-linkbtn" onClick={v.retry.onRetry}>{v.retry.label}</button></> : null}</p>
      </section>
    );
  }
  return (
    <section className="mx-finding-i" aria-label={v.label}>
      <dl className="mx-finding-d">
        {(v.rows ?? []).map((r) => <div key={r.label} data-unknown={r.unknown ? "" : undefined}><dt>{r.label}</dt><dd>{r.value}</dd></div>)}
      </dl>
    </section>
  );
}

export function FindingCard({ id, sev, sevLabel, title, reach, flag, facts = [], keys, action, intel }: FindingCardProps) {
  const shown = facts.filter((f) => f.value !== null && f.value !== undefined && f.value !== "");
  return (
    <article className="mx-finding" aria-label={`${id} ${citedPlain(title)}`}>
      <div className="mx-finding-h">
        <SeverityPill sev={sev} label={sevLabel} />
        <code className="mx-finding-id">{id}</code>
        {flag}
      </div>
      <p className="mx-finding-t"><CitedText text={title} /></p>
      {reach ? <p className="mx-muted">{reach}</p> : null}
      {shown.length ? (
        <dl className="mx-finding-d">
          {shown.map((f) => <div key={f.label}><dt>{f.label}</dt><dd>{f.value}</dd></div>)}
        </dl>
      ) : null}
      {keys && keys.shown.length ? (
        <p className="mx-finding-k"><span className="mx-muted">{keys.label}</span> <code className="mx-code" data-wrap>{keys.shown.join(", ")}</code>{keys.more ? <span className="mx-muted"> {keys.more}</span> : null}</p>
      ) : null}
      {intel ? <Intel v={intel} /> : null}
      {action ? <div className="mx-finding-a">{action}</div> : null}
    </article>
  );
}
