"use client";

import { useId, useState, type ReactNode } from "react";
import { errorSentence } from "@/lib/api/v2/client";
import { t } from "@/lib/v2/i18n";
import { useCan } from "@/lib/permissions";
import { Popover } from "./Popover";
import { useToast } from "./Toast";

export interface ExportFormat { id: string; label: string; hint?: string }

/**
 * The one export control. It lists only the formats the endpoint offers, runs `onExport(format)` (which must download and
 * return the saved file name), toasts the name, and on failure shows the reason with Retry. `count` makes the button read "Export N rows"
 * and, without a `summary`, states the scope as that count. `size` is shown only when the endpoint states it; while the file is
 * prepared a progress bar shows. `options` are extra choices the endpoint takes (which records, which load), shown under the format.
 * `tip` is the trigger's tooltip.
 */
export function ExportMenu({ formats, onExport, count, summary, size, personalData, disabled, label, triggerLabel, options, tip }: {
  formats: ExportFormat[]; onExport: (format: string) => Promise<unknown>;
  count?: number; summary?: string; size?: string; personalData?: boolean; disabled?: boolean; label?: string; triggerLabel?: string; options?: ReactNode; tip?: string;
}) {
  const toast = useToast();
  const allowed = useCan()("export");
  const name = useId();
  const [fmt, setFmt] = useState(formats[0]?.id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const title = label ?? t("Export");
  const go = async (close: () => void) => {
    setBusy(true); setError("");
    try {
      const r = await onExport(fmt);
      const file = typeof r === "string" ? r : (r as { filename?: string } | undefined)?.filename;
      toast(file ? t("Saved {name}.", { name: file }) : t("The file is ready."), "good");
      close();
    } catch (e) { setError(errorSentence(e, t("The export could not be saved"))); }
    finally { setBusy(false); }
  };
  return (
    <Popover label={title} align="end" panelClassName="mx-export" triggerClassName="mx-btn" triggerProps={{ "data-variant": "secondary", title: tip }}
      trigger={<>{triggerLabel ?? title}</>}>
      {(close) => (
        <div className="mx-export-body">
          <fieldset className="mx-export-fmt" disabled={busy} title={busy ? t("Wait for the export to finish.") : undefined}>
            <legend className="mx-field-l">{t("Format")}</legend>
            {formats.map((f) => (
              <label key={f.id} className="mx-export-opt">
                <input type="radio" name={name} value={f.id} checked={fmt === f.id} onChange={() => setFmt(f.id)} />
                <span>{f.label}{f.hint ? <span className="mx-muted">{` ${f.hint}`}</span> : null}</span>
              </label>
            ))}
          </fieldset>
          {options}
          {summary || count !== undefined ? <p className="mx-muted">{summary ?? t("{n, plural, one {# row} other {# rows}} in the current view.", { n: count ?? 0 })}</p> : null}
          {size ? <p className="mx-muted">{t("About {size}.", { size })}</p> : null}
          {busy ? <progress className="mx-export-progress" aria-label={t("Preparing the file")} /> : null}
          {personalData ? <p className="mx-muted">{t("This file holds personal data. The export is recorded in the audit log.")}</p> : null}
          {allowed ? null : <p className="mx-muted">{t("Your role does not allow exports.")}</p>}
          {error ? <p className="mx-field-e" role="alert">{error}</p> : null}
          <button type="button" className="mx-btn" data-variant="primary" disabled={disabled || !allowed || busy || !fmt} title={busy ? t("Wait for the last action to finish.") : !allowed ? t("Your role does not allow exports.") : !fmt ? t("Choose a format first.") : disabled ? (tip ?? undefined) : undefined} onClick={() => void go(close)}>
            {error ? t("Retry") : count === undefined ? t("Export") : t("Export {n} rows", { n: count })}
          </button>
        </div>
      )}
    </Popover>
  );
}
