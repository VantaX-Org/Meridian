import Link from "next/link";

export type StageTone = "go" | "watch" | "stop" | "none";
export interface StageDot { id: string; label: string; tone: StageTone; href?: string; title?: string }

/**
 * The hero visual of an Understand screen on the ink stage: one large score and the field of objects under it,
 * one dot per object coloured by its gate (cobalt at 85 or more, amber from 70, vermilion under 70). Every dot has a text name.
 */
export function StageScore({ value, label, naLabel, caption, field, fieldLabel }: { value: number | null; label: string; naLabel: string; caption?: string; field: StageDot[]; fieldLabel: string }) {
  return (
    <figure className="mx-stagescore" aria-label={label}>
      <p className="mx-stagescore-n mx-num" data-testid="stage-score">{value === null ? naLabel : Math.round(value)}</p>
      <figcaption className="mx-stagescore-l">{label}{caption ? <span className="mx-muted"> {caption}</span> : null}</figcaption>
      {field.length ? (
        <ul className="mx-stagescore-f" aria-label={fieldLabel}>
          {field.map((d) => (
            <li key={d.id}>
              {d.href
                ? <Link href={d.href} className="mx-stagescore-d" data-tone={d.tone} title={d.title ?? d.label} aria-label={d.label} />
                : <span className="mx-stagescore-d" data-tone={d.tone} title={d.title ?? d.label} role="img" aria-label={d.label} />}
            </li>
          ))}
        </ul>
      ) : null}
    </figure>
  );
}
