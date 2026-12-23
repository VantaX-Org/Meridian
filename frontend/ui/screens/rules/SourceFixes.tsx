"use client";

import type { SourceFixEvidence as Evidence } from "@/lib/api/v2/object";
import { formatDate } from "@/lib/format";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Badge, FieldChip } from "@/ui/kit";

/** The source chip and the evidence of a rule mined from fixes made in SAP after a record was created. */
export function SourceFixes({ evidence: e }: { evidence: Evidence | null | undefined }) {
  if (!e) return null;
  const roles = Object.entries(e.by_role ?? {}).sort(([, a], [, b]) => b - a);
  return (
    <section className="mx-section" aria-label={t("Fixes made in SAP after creation")}>
      <p><Badge tone="info">{t("From fixes made in SAP after creation")}</Badge></p>
      <p>{t("{n} of {m} records created in the last {k} months had this field changed within {d} days", { n: whole(e.records), m: whole(e.created_in_window), k: e.window_months ?? 12, d: e.days_window ?? 14 })}</p>
      {e.value_old != null || e.value_new != null ? <p>{t("Changed from {old} to {new}", { old: e.value_old ?? t("Blank"), new: e.value_new ?? t("Blank") })}</p> : null}
      {e.median_days != null ? <p>{t("Median time to the fix: {n, plural, one {# day} other {# days}}", { n: e.median_days })}</p> : null}
      {roles.length ? <p>{t("Fixed by")}{": "}{roles.map(([r, n]) => `${r} (${whole(n)})`).join(", ")}</p> : null}
      {e.tcode_create || e.tcode_change ? <p>{t("Created with")} {e.tcode_create ? <FieldChip code={e.tcode_create} /> : t("n/a")} {t("and changed with")} {e.tcode_change ? <FieldChip code={e.tcode_change} /> : t("n/a")}</p> : null}
      {e.left_unfixed != null ? <p>{t("{n, plural, one {# record still holds} other {# records still hold}} the old value", { n: e.left_unfixed })}</p> : null}
      {e.first_at && e.last_at ? <p className="mx-muted">{t("Seen between {a} and {b}", { a: formatDate(e.first_at, "date"), b: formatDate(e.last_at, "date") })}</p> : null}
    </section>
  );
}
