import type { ReactNode } from "react";
import { t } from "@/lib/v2/i18n";

/** The documents a citation token names (sap/dictionaries/migration/move_checks.yaml `citations`). */
const DOCS: Record<string, { label: () => string; title: () => string; href?: string }> = {
  MO: {
    label: () => t("SAP Migration Objects guide"),
    title: () => t("SAP, \"Migration Objects for SAP S/4HANA\" (on-premise 1909): the document that names each Migration Cockpit object and what it needs loaded first. Opens the PDF on help.sap.com."),
    href: "https://help.sap.com/doc/69dd0f1ef0034261ab6e617e0b2beb21/1909.000/en-US/MigrationObjects_OP_EN.pdf",
  },
  CVI: {
    label: () => t("SAP Note 2265093"),
    title: () => t("SAP Note 2265093, S4TWL - Business Partner Approach: in S/4HANA every customer and supplier is a role of one business partner (customer/vendor integration)."),
  },
  DDIC: {
    label: () => t("SAP ECC 6.0 data dictionary"),
    title: () => t("The table and field definitions of SAP ECC 6.0 that Meridian ships and checks against."),
  },
};

// "[MO] p.111-115, p.177-184": the token and the pages after it; a slice that spells the guide out before its token
// ("SAP, Migration Objects for SAP S/4HANA (on-premise 1909) [MO] p.70") reads the same
const TOKEN = /(?:SAP, Migration Objects for SAP S\/4HANA \(on-premise 1909\) )?\[(MO|CVI|DDIC)\]((?:,? ?p\.\d+(?:-\d+)?)*)/g;

const readable = (doc: string, pages?: string) => {
  const d = DOCS[doc];
  if (!d) return `[${doc}]`;
  return pages ? t("{doc}, p. {pages}", { doc: d.label(), pages }) : d.label();
};
const pagesOf = (after: string) => [...after.matchAll(/p\.(\d+(?:-\d+)?)/g)].map((p) => p[1]).join(", ") || undefined;

/** The text with its citation tokens read out, as plain text (for a label or a title). */
export const citedPlain = (text: string): string => text.replace(TOKEN, (_m, doc: string, after: string) => readable(doc, pagesOf(after)));

/** A citation read out: "SAP Migration Objects guide, p. 95", the full reference as its tooltip, a link to it. */
export function Cite({ doc, pages }: { doc: string; pages?: string }) {
  const d = DOCS[doc];
  const text = readable(doc, pages);
  if (!d) return <>{text}</>;
  return d.href
    ? <a className="mx-cite" href={d.href} target="_blank" rel="noreferrer" title={d.title()}>{text}</a>
    : <span className="mx-cite" title={d.title()}>{text}</span>;
}

/** Text with its citation tokens ("[MO] p.70") set as readable sources; everything else as written. */
export function CitedText({ text }: { text: string }): ReactNode {
  const out: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(TOKEN)) {
    if (m.index > at) out.push(text.slice(at, m.index));
    out.push(<Cite key={m.index} doc={m[1]} pages={pagesOf(m[2])} />);
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push(text.slice(at));
  return <>{out}</>;
}
