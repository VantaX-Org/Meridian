/** TABLE-FIELD, the key form some APIs send, reads TABLE.FIELD like every other screen. */
export const fieldCode = (code: string): string => (/^[A-Z][A-Z0-9_/]*-[A-Z][A-Z0-9_/]*$/.test(code) ? code.replace("-", ".") : code);

/** A SAP field: the technical code in mono, its plain description beside it. */
export function FieldChip({ code, description, wrap }: { code: string; description?: string; /** Let a long code, such as a URL, wrap instead of running on one line. */ wrap?: boolean }) {
  return (
    <span className="mx-fieldchip" data-wrap={wrap ? "" : undefined}>
      <code className="mx-code">{fieldCode(code)}</code>
      {description ? <span title={description}>{description}</span> : null}
    </span>
  );
}
