export type Survivor = "a" | "b";
export interface PairField { field: string; label: string; a: string | null; b: string | null }

/** Two records field by field. Differing fields are marked with a text flag and offer a survivor choice. */
export function PairCompare({ fields, headA, headB, differsLabel, blankLabel, pickLabel, choice, onChoose }: {
  fields: PairField[]; headA: string; headB: string; differsLabel: string; blankLabel: string; pickLabel: (label: string, side: Survivor) => string;
  choice: Record<string, Survivor | undefined>; onChoose: (field: string, side: Survivor) => void;
}) {
  const cell = (x: string | null) => (x === null || x === "" ? <span className="mx-muted">{blankLabel}</span> : x);
  return (
    <table className="mx-pc">
      <thead><tr><th scope="col" /><th scope="col">{headA}</th><th scope="col">{headB}</th></tr></thead>
      <tbody>
        {fields.map((f) => {
          const diff = (f.a ?? "") !== (f.b ?? "");
          return (
            <tr key={f.field} data-diff={diff ? "" : undefined}>
              <th scope="row">{f.label}{diff ? <span className="mx-pc-flag">{differsLabel}</span> : null}</th>
              {(["a", "b"] as const).map((side) => (
                <td key={side} data-win={choice[f.field] === side ? "" : undefined}>
                  {diff ? <label className="mx-pc-pick"><input type="radio" name={`pc-${f.field}`} aria-label={pickLabel(f.label, side)} checked={choice[f.field] === side} onChange={() => onChoose(f.field, side)} /><span className="mx-code">{cell(f[side])}</span></label> : <span className="mx-code">{cell(f[side])}</span>}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
