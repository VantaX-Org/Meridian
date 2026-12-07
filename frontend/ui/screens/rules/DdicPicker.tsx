"use client";

import { useState } from "react";
import { t } from "@/lib/v2/i18n";
import { Button, Field, FieldChip, Input } from "@/ui/kit";
import { useDdicFields } from "./queries";

/** GET /ddic/fields: look a TABLE.FIELD up in the standard dictionary and hand it to the rule builder. */
export function DdicPicker({ suggestion, onPick }: { suggestion: string; onPick: (field: string, text: string) => void }) {
  const [text, setText] = useState(suggestion);
  const [asked, setAsked] = useState<string[]>([]);
  const q = useDdicFields(asked);
  const found = q.data?.fields ?? [];
  const ask = () => setAsked(text.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean).slice(0, 100));
  return (
    <div className="mx-rules-form">
      <Field label={t("Look up a field in the dictionary")} hint={t("Type TABLE.FIELD, several separated by commas, such as MARA.MTART")}>
        <Input value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") ask(); }} />
      </Field>
      <div className="mx-rules-row">
        <Button variant="secondary" title={t("Read the dictionary entry of each field typed")} disabled={!text.trim() || q.isFetching} onClick={ask}>{t("Look up")}</Button>
      </div>
      {q.isError ? <p className="mx-muted">{t("The dictionary could not be read.")}</p> : null}
      {found.map((f) => {
        const code = `${f.table}.${f.field}`;
        return (
          <div key={code} className="mx-rules-row">
            <FieldChip code={code} description={f.description ?? t("Not in the standard dictionary")} />
            {f.data_element ? <FieldChip code={f.data_element} description={t("Data element")} /> : null}
            {f.check_table ? <FieldChip code={f.check_table} description={f.check_table_description ?? t("Check table")} /> : null}
            {f.type ? <span className="mx-muted">{f.length ? `${f.type} ${f.length}` : f.type}</span> : null}
            <Button variant="ghost" title={t("Use {field} as the field of the rule", { field: code })} disabled={f.missing} onClick={() => onPick(f.field, f.description ?? "")}>{t("Use this field")}</Button>
          </div>
        );
      })}
    </div>
  );
}
