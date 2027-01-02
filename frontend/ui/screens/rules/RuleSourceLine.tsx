import { t } from "@/lib/v2/i18n";
import type { RuleSource, RuleSourceProof } from "@/lib/api/v2/object";

const EVIDENCE: Record<RuleSourceProof["evidence"], () => string> = {
  check_table: () => t("values from check table"),
  picklist: () => t("values from picklist"),
  foreign_key: () => t("foreign key to"),
  domain_fixed_values: () => t("fixed values of domain"),
  key_field: () => t("key field of table"),
  primary_key: () => t("primary key"),
  data_type: () => t("data type"),
};

function Proof({ p }: { p: RuleSourceProof }) {
  return (
    <>
      <code className="mx-code">{p.object}</code>, {EVIDENCE[p.evidence]()}
      {p.target ? <> <code className="mx-code">{p.target}</code></> : null}
      {p.odata ? <>, {t("OData property")} <code className="mx-code">{p.odata}</code></> : null}
      {p.unconfirmed ? <span className="mx-muted"> {t("The OData property is not yet confirmed against a live $metadata document.")}</span> : null}
    </>
  );
}

/** Where a rule comes from, in one line: the SAP dictionary object that proves it, the SAP document it cites, or
 * Meridian practice. SAP identifiers in IBM Plex Mono. Nothing for a tenant's own rule. */
export function RuleSourceLine({ source }: { source?: RuleSource | null }) {
  if (!source) return null;
  return (
    <div className="mx-rule-source">
      <p>
        <span className="mx-muted">{t("Rule source")}</span>{" "}
        {source.kind === "dictionary" && source.dictionary ? (
          <>{t("SAP dictionary")}: <Proof p={source.dictionary} /></>
        ) : source.kind === "sap_citation" ? (
          <>{t("SAP citation")}: {source.citation}</>
        ) : (
          t("Meridian practice")
        )}
      </p>
      {source.kind === "sap_citation" && source.dictionary ? (
        <p>{t("SAP dictionary")}: <Proof p={source.dictionary} /></p>
      ) : null}
      {source.kind === "meridian_practice" ? (
        <p className="mx-muted">
          {t("No SAP dictionary object or SAP document proves this rule. The reason given is Meridian's own.")}
          {source.needs_citation ? ` ${t("Citation pending review.")}` : ""}
        </p>
      ) : null}
    </div>
  );
}
