/**
 * Client side of the multi-file upload: check a file before it is sent, read the hidden `_meridian` marker sheet
 * (version_id, module, kind) a downloaded workbook carries, and run uploads a few at a time. The upload itself is
 * lib/api/v2/roundtrip.ts (POST /upload/roundtrip), unchanged.
 */
import { t } from "@/lib/v2/i18n";

export const MAX_BYTES = 25 * 1024 * 1024;

/** The sentence that stops a file before upload, or null when it may go. */
export function checkFile(file: File): string | null {
  if (!/\.(xlsx|csv)$/i.test(file.name)) return t("Upload the Excel (.xlsx) or CSV file you exported.");
  if (file.size > MAX_BYTES) return t("The file is larger than 25 MB.");
  return null;
}

export interface Marker {
  version_id?: string;
  module?: string;
  kind?: string;
  rows?: string;
}

/** The marker of a workbook Meridian wrote; empty for a CSV, a foreign workbook or one that cannot be read. */
export async function readMarker(file: File): Promise<Marker> {
  if (!/\.xlsx$/i.test(file.name)) return {};
  try {
    const XLSX = await import("xlsx");
    const book = XLSX.read(await file.arrayBuffer(), { type: "array", sheets: "_meridian" });
    const sheet = book.Sheets._meridian;
    if (!sheet) return {};
    const rows = XLSX.utils.sheet_to_json<unknown[]>(sheet, { header: 1 });
    const out: Record<string, string> = {};
    for (const [k, v] of rows) if (typeof k === "string" && v != null) out[k] = String(v);
    return { version_id: out.version_id, module: out.module, kind: out.kind, rows: out.rows };
  } catch {
    return {};
  }
}

/** Runs `work` on every item, at most `size` at once, in order of start. */
export async function pool<T>(items: T[], size: number, work: (item: T) => Promise<void>): Promise<void> {
  let next = 0;
  const lane = async () => {
    while (next < items.length) await work(items[next++]);
  };
  await Promise.all(Array.from({ length: Math.min(size, items.length) }, lane));
}

/** The header row and the first data rows of a file, for column matching. A Meridian workbook is read on its
 * "Records to clean" sheet, where the header is the widest of the first rows; a CSV's header is its first line. */
export async function readHead(file: File, size = 5): Promise<{ headers: string[]; rows: string[][] }> {
  try {
    const XLSX = await import("xlsx");
    const book = /\.csv$/i.test(file.name) ? XLSX.read(await file.text(), { type: "string" }) : XLSX.read(await file.arrayBuffer(), { type: "array" });
    // i18n-ignore: the workbook's sheet name, written by the export engine in English
    const name = book.SheetNames.includes("Records to clean") ? "Records to clean" : book.SheetNames.find((n) => !n.startsWith("_")) ?? book.SheetNames[0];
    const all = XLSX.utils.sheet_to_json<unknown[]>(book.Sheets[name], { header: 1, defval: "" }).map((r) => r.map((c) => String(c ?? "").trim()));
    const filled = (r: string[]) => r.filter(Boolean).length;
    const at = all.slice(0, 12).reduce((best, r, i) => (filled(r) > filled(all[best] ?? []) ? i : best), 0);
    const headers = (all[at] ?? []).filter(Boolean);
    return { headers, rows: all.slice(at + 1, at + 1 + size).map((r) => r.slice(0, headers.length)) };
  } catch {
    return { headers: [], rows: [] };
  }
}
