import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from "react";

/** A label around its control, with an optional hint and an error (announced). Pass an Input, Select or Toggle as children. */
export function Field({ label, hint, error, children }: { label: string; hint?: string; error?: string; children: ReactNode }) {
  return (
    <label className="mx-field">
      <span className="mx-field-l">{label}</span>
      {children}
      {error ? <span className="mx-field-e" role="alert">{error}</span> : hint ? <span className="mx-muted">{hint}</span> : null}
    </label>
  );
}

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className="mx-input" />;
}

/** A multi-line input (notes, YAML). Same look as Input; set `mono` for code. */
export function Textarea({ mono, ...rest }: { mono?: boolean } & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea {...rest} className="mx-input mx-textarea" data-mono={mono ? "" : undefined} />;
}

type Opt = { value: string; label: string };
/** A native select; `groups` adds labelled option groups (optgroup) after the plain `options`. */
export function Select({ options, groups, ...rest }: { options: Opt[]; groups?: { label: string; options: Opt[] }[] } & SelectHTMLAttributes<HTMLSelectElement>) {
  const opt = (o: Opt) => <option key={o.value} value={o.value}>{o.label}</option>;
  return (
    <select {...rest} className="mx-input">
      {options.map(opt)}
      {(groups ?? []).filter((g) => g.options.length).map((g) => <optgroup key={g.label} label={g.label}>{g.options.map(opt)}</optgroup>)}
    </select>
  );
}

/** An on/off switch with its label. `hideLabel` keeps the label for screen readers only, for a switch under a column header. */
export function Toggle({ label, checked, onChange, disabled, hideLabel, title }: { label: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; hideLabel?: boolean; title?: string }) {
  return (
    <label className="mx-toggle" title={title}>
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span className={hideLabel ? "mx-sr" : undefined}>{label}</span>
    </label>
  );
}
