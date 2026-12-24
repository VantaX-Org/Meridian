"use client";

import type { KeyMapping } from "@/lib/api/v2/compare";
import { formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Card, FieldChip } from "@/ui/kit";

/** Why the agreed mapping was not applied to one object, in words. */
export function notAppliedWords(reason: "too_large" | "no_file" | null): string {
  return reason === "no_file" ? t("The agreed mapping file is missing, so it was not applied.") : t("The agreed mapping changes too many keys to apply here.");
}

/**
 * What the agreed key forecast did to this comparison or run: how many keys it translated, whether it is older than
 * the data, and how many records await numbers. Nothing is shown when no forecast is agreed.
 */
export function KeyMappingBlock({ km }: { km: KeyMapping | null | undefined }) {
  if (!km || !km.objects || Object.keys(km.objects).length === 0) return null;
  const entries = Object.entries(km.objects);
  const total = entries.reduce((n, [, o]) => n + (o.applied ? o.mapped : 0), 0);
  const awaiting = entries.reduce((n, [, o]) => n + (o.awaiting_numbers ?? 0), 0);
  const missing = km.not_in_mapping ?? 0;
  return (
    <Card title={t("Agreed key mapping")} sub={t("{n, plural, one {# key translated by the agreed mapping} other {# keys translated by the agreed mapping}}", { n: total })}>
      <div className="mx-col">
        <ul>
          {entries.map(([name, o]) => (
            <li key={name}><FieldChip code={name} /> {o.applied ? t("{n, plural, one {# key translated} other {# keys translated}}", { n: o.mapped }) : notAppliedWords(o.reason)}</li>
          ))}
        </ul>
        {missing > 0 ? <p role="status">{t("The agreed mapping is older than this data. Run the forecast again.")} <span className="mx-muted">{t("{n, plural, one {# key is not in it.} other {# keys are not in it.}}", { n: missing })}</span></p> : null}
        {awaiting > 0 ? <p className="mx-muted">{t("{n} records are waiting for numbers from the target and are not mapped yet.", { n: formatInt(awaiting) })}</p> : null}
      </div>
    </Card>
  );
}
