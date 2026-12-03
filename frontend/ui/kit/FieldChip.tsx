import { t } from "@/lib/v2/i18n";

/** TABLE-FIELD, the key form some APIs send, reads TABLE.FIELD like every other screen. */
export const fieldCode = (code: string): string => (/^[A-Z][A-Z0-9_/]*-[A-Z][A-Z0-9_/]*$/.test(code) ? code.replace("-", ".") : code);

const bare = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");

/** A SAP field: the technical code in mono, its plain description beside it. Mono is for identifiers only, so a code
 * with spaces (prose such as a simplification item) is set in the text face, and a code that only repeats its name
 * ("api" beside "API") is dropped. */
export function FieldChip({ code, description, wrap }: { code: string; description?: string; /** Let a long code, such as a URL, wrap instead of running on one line. */ wrap?: boolean }) {
  if (description && bare(code) === bare(description)) return <span className="mx-fieldchip" data-wrap={wrap ? "" : undefined}><span title={description}>{description}</span></span>;
  return (
    <span className="mx-fieldchip" data-wrap={wrap ? "" : undefined}>
      {/\s/.test(code.trim()) ? <span className="mx-fieldchip-text">{code}</span> : <code className="mx-code">{fieldCode(code)}</code>}
      {description ? <span title={description}>{description}</span> : null}
    </span>
  );
}

/** A row of field chips that stops at `max` and says how many more, so a long list never runs past its card. */
export function FieldChips({ items, max = 3 }: { items: { code: string; description?: string }[]; max?: number }) {
  const rest = items.slice(max);
  return (
    <span className="mx-fieldchips">
      {items.slice(0, max).map((i) => <FieldChip key={i.code} code={i.code} description={i.description} />)}
      {rest.length ? <span className="mx-muted" title={rest.map((i) => i.description ?? i.code).join(", ")}>{t("+{n} more", { n: rest.length })}</span> : null}
    </span>
  );
}
