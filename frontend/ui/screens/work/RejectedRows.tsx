"use client";

import { t } from "@/lib/v2/i18n";
import { describeField, describeTable } from "@/lib/v2/sap-fields";
import { flaggedCsv, rejectedCsv, type FlaggedCell, type RejectedRow } from "@/lib/api/v2/roundtrip";
import { flagReason } from "@/lib/api/v2/upload-checks";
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
            <Button title={t("Only the rows that matched nothing, with the reason for each, as CSV")}
              onClick={() => saveBlob(new Blob([rejectedCsv([...rows])], { type: "text/csv" }), "rejected_rows.csv")}>{t("Download the rejected rows")}</Button>
          </div>
        </>
      ) : null}
    </div>
  );
}

/** Only the cells an upload check flagged (table, key, field with its description, reason) as CSV: the rows to fix,
 * not the whole workbook again. The check lists at most 200 cells; the tooltip says so when more were flagged. */
export function FlaggedDownload({ cells, total, name }: { cells: readonly FlaggedCell[]; total?: number; name: string }) {
  const n = Math.max(total ?? 0, cells.length);
  if (!n) return null;
  return (
    <Button disabled={!cells.length}
      title={!cells.length ? t("The check did not list the flagged cells. Check the file again.")
        : n > cells.length ? t("The file holds the first {n} of {total} flagged cells. Fix them and check the file again to see the rest.", { n: cells.length, total: n })
        : t("Only the flagged cells, with the field and why each was rejected, as CSV")}
      onClick={() => saveBlob(new Blob([flaggedCsv(cells, flagReason)], { type: "text/csv" }), `${name}_rows_to_fix.csv`)}>
      {t("Download {n} to fix", { n })}
    </Button>
  );
}
