"use client";
import { useState } from "react";
import { Confirm } from "./Confirm";

export type CleanMode = "manual" | "auto";
export interface ModeLabels { group: string; manual: string; auto: string; confirmTitle: string; confirmBody: string; confirm: string; cancel: string }

/** Manual or Auto for one object. Switching to Auto asks first; switching back does not. */
export function ModeSwitch({ object, mode, labels, onChange, disabled }: { object: string; mode: CleanMode; labels: ModeLabels; onChange: (m: CleanMode) => void; disabled?: boolean }) {
  const [ask, setAsk] = useState(false);
  const pick = (m: CleanMode) => { if (m === mode) return; if (m === "auto") setAsk(true); else onChange(m); };
  return (
    <>
      <div className="mx-mode" role="radiogroup" aria-label={`${labels.group} ${object}`}>
        {(["manual", "auto"] as const).map((m) => (
          <button key={m} type="button" role="radio" aria-checked={mode === m} className="mx-mode-b" data-on={mode === m ? "" : undefined} disabled={disabled} onClick={() => pick(m)}>{labels[m]}</button>
        ))}
      </div>
      <Confirm open={ask} title={labels.confirmTitle} confirmLabel={labels.confirm} cancelLabel={labels.cancel} onCancel={() => setAsk(false)} onConfirm={() => { setAsk(false); onChange("auto"); }}>
        <p>{labels.confirmBody}</p>
      </Confirm>
    </>
  );
}
