export interface TripleScore { module: string; source: number | null; projected: number | null; actual: number | null; actual_reason?: string }
export interface TripleLabels { source: string; projected: string; actual: string; na: string; reasonSourceToProjected: string; reasonProjectedToActual: string }

const v = (n: number | null, na: string) => (n === null ? na : String(Math.round(n * 10) / 10));

/** Source, projected target and actual target side by side, with the reason for each gap between them. Extends DqsPair. */
export function DqsTriple({ scores, labels, nameOf }: { scores: TripleScore[]; labels: TripleLabels; nameOf: (module: string) => string }) {
  const cols = [["source", labels.source], ["projected", labels.projected], ["actual", labels.actual]] as const;
  return (
    <div className="mx-triple">
      {scores.map((s) => (
        <section key={s.module} className="mx-triple-r" data-module={s.module} aria-label={nameOf(s.module)}>
          <h3 className="mx-triple-n">{nameOf(s.module)}</h3>
          <div className="mx-triple-g">
            {cols.map(([k, name], i) => (
              <div key={k} className="mx-triple-c" data-k={k}>
                <span className="mx-pair-l">{name}</span>
                <span className="mx-pair-v mx-num">{v(s[k], labels.na)}</span>
                <span className="mx-bar" aria-hidden="true"><span data-k={k} style={{ inlineSize: `${s[k] ?? 0}%` }} /></span>
                {i < 2 ? <span className="mx-triple-why mx-muted">{i === 0 ? labels.reasonSourceToProjected : (s.actual_reason ?? labels.reasonProjectedToActual)}</span> : null}
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
