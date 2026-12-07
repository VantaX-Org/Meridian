"use client";

import { useState } from "react";
import type { LoadOptions } from "@/lib/api/v2/migration";
import { t } from "@/lib/v2/i18n";
import { Input } from "@/ui/kit";

/** Everything or only the rows changed since a date, for the load files. `last` (the last load, ISO) prefills the date. */
export function useLoadMode(last?: string | null) {
  const [mode, setMode] = useState<LoadOptions["load_mode"]>("full");
  const [picked, setSince] = useState<string | null>(null);
  const since = picked ?? (last ? last.slice(0, 10) : "");
  const opts: LoadOptions = { load_mode: mode, since: since || null };
  /** Why the load files cannot be built yet, or "" when they can. */
  const why = mode === "incremental" && !since ? t("Pick the date the changes start from.") : "";
  return { mode, setMode, since, setSince, opts, why, last: last ?? null };
}

export function LoadMode({ load }: { load: ReturnType<typeof useLoadMode> }) {
  const { mode, setMode, since, setSince, last } = load;
  const inc = mode === "incremental";
  return (
    <div className="mx-field" data-testid="load-mode">
      <span className="mx-field-l" aria-hidden>{t("What to load")}</span>
      <div className="mx-mode" role="radiogroup" aria-label={t("What to load")}>
        <button type="button" role="radio" aria-checked={!inc} className="mx-mode-b" data-on={!inc ? "" : undefined}
          title={t("Every record and its full history. Use it for the first load.")} onClick={() => setMode("full")}>{t("Everything")}</button>
        <button type="button" role="radio" aria-checked={inc} className="mx-mode-b" data-on={inc ? "" : undefined}
          title={t("Only the rows changed on or after the date. Use it for a top-up load.")} onClick={() => setMode("incremental")}>{t("Only changes since")}</button>
      </div>
      {inc ? (
        <Input type="date" aria-label={t("Changes since")} value={since} onChange={(e) => setSince(e.target.value)}
          title={last ? t("Prefilled with the last load date.") : t("Pick the date the changes start from.")} />
      ) : null}
      {inc && last ? <span className="mx-muted">{t("Prefilled with the last load date.")}</span> : null}
    </div>
  );
}
