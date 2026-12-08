"use client";

/** The sheets of the cleaning workbook, as GET /reports/catalogue lists them (entry cleaning_workbook, sections in the
 * order api/services/cleaning_workbook.py writes them). Counts go on Records to clean only: the other sheets explain. */
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getCatalogue } from "@/lib/api/v2/reports";
import { t } from "@/lib/v2/i18n";
import { DataTable, EmptyState, ErrorState, Skeleton } from "@/ui/kit";
import { compactCount } from "@/ui/screens/object/format";

/** The note each sheet carries in the workbook (SheetSpec.note in cleaning_workbook.py). */
const NOTE: Record<string, () => string> = {
  "Start here": () => t("Read this first: what the file is and the four steps."),
  "Allowed values": () => t("The values you can type. Status values first, then the codes each rule accepts."),
  Examples: () => t("Up to two real records per rule where Meridian can work out the fix."),
  "How to use": () => t("The steps of the clean cycle, in order."),
  "Column guide": () => t("What each column in Records to clean means, and which ones you fill in."),
  Summary: () => t("One row per failing rule, most severe first."),
  "Required fields missing": () => t("Records whose mandatory field is empty, field by field, most blanks first."),
  Instructions: () => t("Why each rule matters and numbered steps to fix it."),
  "Fix template": () => t("The fields you will edit: code, meaning, whether it is mandatory and the values it accepts."),
  "Fix batches": () => t("The fix batches Aletheia plans for this run, when it plans any."),
  "Records to clean": () => t("Every failing record with its value, suggestion and instruction. Required fields that are empty come first."),
};
const NAME: Record<string, () => string> = {
  "Start here": () => t("Start here"), "Allowed values": () => t("Allowed values"), Examples: () => t("Examples"),
  "How to use": () => t("How to use"), "Column guide": () => t("Column guide"), Summary: () => t("Summary"),
  "Required fields missing": () => t("Required fields missing"), Instructions: () => t("Instructions"),
  "Fix template": () => t("Fix template"), "Fix batches": () => t("Fix batches"), "Records to clean": () => t("Records to clean"),
};
// i18n-ignore: the sheet name the server sends, matched, never shown
const RECORDS = "Records to clean";

export function useWorkbookSheets(versionId: string | null | undefined, mod: string | null | undefined) {
  const fx = useFixture();
  return useQuery({
    queryKey: ["v2", "cleaning-catalogue", fx, versionId ?? null, mod ?? null],
    queryFn: async () => (await getCatalogue({ version_id: versionId ?? undefined, module: mod ?? undefined })).find((e) => e.id === "cleaning_workbook")?.sections ?? [],
    enabled: !!mod, staleTime: 300_000, retry: false,
  });
}

interface Row { id: string; name: string; note: string; records: boolean }

export function WorkbookSheets({ versionId, mod, records, cells, prefilled }: {
  versionId?: string | null; mod?: string | null; records: number | null; cells: number | null; prefilled: number | null;
}) {
  const q = useWorkbookSheets(versionId, mod);
  if (!mod) return <EmptyState heading={t("Pick an object to see its workbook")} body={t("The sheets depend on the object.")} />;
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading the sheets of the workbook")} />;
  if (q.isError) return <ErrorState heading={t("The sheets of the workbook could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const rows: Row[] = (q.data ?? []).map((s, i) => ({ id: String(i + 1), name: NAME[s]?.() ?? s, note: NOTE[s]?.() ?? "", records: s === RECORDS }));
  if (!rows.length) return <EmptyState heading={t("No workbook for this object")} body={t("The server lists no cleaning workbook for this object.")} />;
  const n = (v: number | null, on: boolean) => (on && v !== null ? compactCount(v) : "-");
  return (
    <DataTable<Row> label={t("Sheets in the workbook")} rows={rows} rowKey={(s) => s.id}
      columns={[
        { key: "name", label: t("Sheet"), render: (s) => <><span className="mx-code">{s.id}</span> <b>{s.name}</b>{s.note ? <div className="mx-muted">{s.note}</div> : null}</> },
        { key: "records", label: t("Records"), align: "end", render: (s) => n(records, s.records) },
        { key: "cells", label: t("Cells to fix"), align: "end", render: (s) => n(cells, s.records) },
        { key: "pre", label: t("Prefilled"), align: "end", render: (s) => n(prefilled, s.records) },
      ]} />
  );
}
