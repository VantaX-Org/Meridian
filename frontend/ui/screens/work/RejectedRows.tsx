"use client";

import { t } from "@/lib/v2/i18n";
import { describeField, describeTable } from "@/lib/v2/sap-fields";
import { rejectedCsv, type RejectedRow } from "@/lib/api/v2/roundtrip";
import { saveBlob } from "@/lib/api/v2/work";
import { Button, DataTable, FieldChip } from "@/ui/kit";

/** The rows of an uploaded workbook that matched nothing, with what to do and a CSV of them to fix in Excel. */
export function RejectedRows({ rows, fix }: { rows: readonly RejectedRow[]; fix?: string }) {
  if (!rows.length && !fix) return null;
  return (
    <div>
      {fix ? <p>{t("What to do")}: {fix}</p> : null}
      {rows.length ? (
        <>
          <DataTable<RejectedRow>
            label={t("Rows the upload could not match")}
            rows={[...rows]}
            rowKey={(r) => `${r.sheet}|${r.row}|${r.key}|${r.field}`}
            columns={[
              { key: "s", label: t("Sheet"), sort: (r) => r.sheet, render: (r) => r.sheet },
              { key: "n", label: t("Row"), align: "end", sort: (r) => r.row, render: (r) => (r.row ? r.row : t("Not located")) },
              { key: "t", label: t("Table"), render: (r) => (r.table ? <FieldChip code={r.table} description={describeTable(r.table) ?? undefined} /> : "") },
              { key: "k", label: t("Record key"), render: (r) => <code className="mx-code">{r.key}</code> },
              { key: "f", label: t("Field"), render: (r) => (r.field ? <FieldChip code={r.field} description={describeField(r.table ? `${r.table}.${r.field}` : r.field) ?? undefined} /> : "") },
              { key: "r", label: t("Reason"), render: (r) => r.reason },
            ]}
          />
          <div className="mx-links">
            <Button onClick={() => saveBlob(new Blob([rejectedCsv([...rows])], { type: "text/csv" }), "rejected_rows.csv")}>{t("Download the rejected rows")}</Button>
          </div>
        </>
      ) : null}
    </div>
  );
}
