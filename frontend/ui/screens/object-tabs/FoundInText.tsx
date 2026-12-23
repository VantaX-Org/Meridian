"use client";

import { t } from "@/lib/v2/i18n";
import { Card, EmptyState, FieldChip, Skeleton, TextSpan } from "@/ui/kit";
import { is404, useObjectAttrs } from "./attrQueries";
import { confidenceText, spanOf, valueText } from "./attrText";

/** Material 360: what the descriptions of one material say, each value with its source text marked, and where SAP holds something else. Hidden when the server has no extraction. */
export function FoundInText({ matnr }: { matnr: string }) {
  const key = `MATNR=${matnr.padStart(18, "0")}`;
  const q = useObjectAttrs("material_master", key);
  if (is404(q.error) || q.isError) return null;
  if (q.isLoading) return <Skeleton lines={3} label={t("Loading attributes")} />;
  const items = q.data?.items ?? [];
  return (
    <Card title={t("Found in text")} sub={t("Values the descriptions of this material hold")}>
      {items.length ? (
        <ul className="mx-list" aria-label={t("Found in text")}>
          {items.map((i) => {
            const sp = spanOf(i);
            return (
              <li key={i.id ?? `${i.target}:${i.method}`} className="w5-item">
                <span><FieldChip code={i.target} description={i.target_name ?? undefined} /> <strong>{valueText(i)}</strong> <span className="mx-muted">{confidenceText(i)}</span></span>
                <TextSpan text={sp.text} start={sp.start} end={sp.end} label={t("Source text of {key}", { key })} />
                {i.existing_value ? <span role="status">{t("The text says {x}; SAP holds {y}.", { x: valueText(i), y: i.existing_value })}</span> : null}
              </li>
            );
          })}
        </ul>
      ) : <EmptyState heading={t("Nothing found in text yet")} body={t("Run it after an extraction that includes classification.")} />}
    </Card>
  );
}
