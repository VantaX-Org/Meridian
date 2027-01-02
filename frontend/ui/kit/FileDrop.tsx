"use client";

import { useId, useState } from "react";
import { currentTag, t } from "@/lib/v2/i18n";

/** A file's size in the reader's number format: kB below a megabyte, MB above. */
export function fileSize(bytes: number): string {
  const mb = bytes >= 1_000_000;
  return new Intl.NumberFormat(currentTag(), { style: "unit", unit: mb ? "megabyte" : "kilobyte", maximumFractionDigits: 1 })
    .format(mb ? bytes / 1_000_000 : Math.max(bytes / 1000, 0.1));
}

/**
 * A file picker with a drop target. The browser's own control ("Choose File, No file chosen") is not shown: the input
 * is visually hidden behind a kit button in the reader's language and keeps the keyboard focus, so Tab, Enter and Space
 * open the picker as before. `status` is the line under the label (the hint, or what the screen says about the file);
 * `file`, when given, is shown as its name and size instead.
 */
export function FileDrop({ accept, onFile, label, status, file }: { accept: string; onFile: (f: File | null) => void; label: string; status?: string; file?: File | null }) {
  const [over, setOver] = useState(false);
  const id = useId();
  const line = file ? t("{name}, {size}", { name: file.name, size: fileSize(file.size) }) : status;
  return (
    <div
      className="mx-drop"
      data-over={over}
      data-chosen={file ? "" : undefined}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); onFile(e.dataTransfer.files[0] ?? null); }}
    >
      <strong>{label}</strong>
      {line ? <span className="mx-muted" role={file ? "status" : undefined}>{line}</span> : null}
      <input id={id} className="mx-drop-input" type="file" accept={accept} aria-label={label} onChange={(e) => onFile(e.target.files?.[0] ?? null)} />
      <label htmlFor={id} className="mx-btn mx-drop-btn" data-variant="secondary" aria-hidden="true">{file ? t("Choose another file") : t("Choose a file")}</label>
    </div>
  );
}
