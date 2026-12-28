import { formatDate } from "@/lib/format";
import type { LedgerRow, Review } from "@/lib/api/v2/ledger";
import { t } from "@/lib/v2/i18n";
import { describeField } from "@/lib/v2/sap-fields";

/** A decision in words. A carried decision names the run it was carried into. */
export function decisionWords(r: { decision: LedgerRow["decision"]; origin?: LedgerRow["origin"]; snapshot_version_id?: string | null }): string {
  if (r.origin === "carry") return t("Carried into run {run}", { run: (r.snapshot_version_id ?? "").slice(0, 8) || t("a later run") });
  switch (r.decision) {
    case "reject": return t("Signed off as not an issue");
    case "waive": return t("Accepted the risk");
    case "accept": case "fix_value": return t("Fix value approved");
    case "withdraw": return t("Taken back");
    case "reopen": return t("Reopened: values changed");
  }
}

/** A field code with its SAP text beside it, where the text is known. */
const fieldWords = (f: string): string => { const d = describeField(f); return d ? `${f} (${d})` : f; };

/** What changed, in one line: the fields for a value change, the user and transaction for an edit in SAP. */
export function changeText(r: Review): string {
  if (r.kind === "input_changed") return r.changed_fields.length ? r.changed_fields.map(fieldWords).join(", ") : t("The judged values changed");
  const date = r.changed_at ? formatDate(r.changed_at, "date") : "";
  if (r.changed_by && r.changed_tcode) return t("Changed by {user} with {tcode} on {date}", { user: r.changed_by, tcode: r.changed_tcode, date });
  if (r.changed_by) return t("Changed by {user} on {date}", { user: r.changed_by, date });
  return t("Changed in SAP, no change document");
}

/** The sentence a source edit review gives about the field it judged: nothing when no field detail was read. */
export function judgedFieldText(r: Pick<Review, "judged_field_changed">): string | null {
  if (r.judged_field_changed === true) return t("The field this decision judged was changed.");
  if (r.judged_field_changed === false) return t("The judged field was not changed.");
  return null;
}
