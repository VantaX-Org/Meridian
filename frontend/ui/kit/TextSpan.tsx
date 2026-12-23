import { t } from "@/lib/v2/i18n";

/**
 * A source text with one span marked, for values found in free text. The offsets are character positions in `text`
 * (UTF-16 units, as the API counts them). An offset outside the text marks nothing and says so, so a wrong offset is
 * never shown as a right one. The rest of the text is muted.
 */
export function TextSpan({ text, start, end, label }: { text: string; start: number; end: number; label?: string }) {
  const ok = Number.isInteger(start) && Number.isInteger(end) && start >= 0 && end > start && end <= text.length;
  if (!ok) return <span className="mx-textspan" aria-label={label}><span className="mx-textspan-rest">{text}</span> <span className="mx-muted">{t("The marked place is outside the text.")}</span></span>;
  return (
    <span className="mx-textspan" aria-label={label}>
      <span className="mx-textspan-rest">{text.slice(0, start)}</span>
      <mark className="mx-textspan-mark">{text.slice(start, end)}</mark>
      <span className="mx-textspan-rest">{text.slice(end)}</span>
    </span>
  );
}
