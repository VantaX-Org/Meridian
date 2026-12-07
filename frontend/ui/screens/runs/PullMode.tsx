"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import type { DownloadScope } from "@/lib/api/system-objects";
import { extractionDryRun, type DryRun } from "@/lib/api/v2/roles";
import { t } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { formatDuration, formatInt } from "@/lib/format";
import { DataTable, FieldChip, Skeleton, StatTile, type Column } from "@/ui/kit";
import { when } from "./util";

/** Full or changes-only pull for one system and object list. Changes only is the default when an earlier pull exists to build on. */
export function usePullMode(system: string, objects: string[], scope: DownloadScope = {}, initial: boolean | null = null) {
  const fx = useFixture();
  const [choice, setChoice] = useState<boolean | null>(initial);
  const q = useQuery({
    queryKey: ["pull-plan", fx, system, [...objects].sort(), scope],
    queryFn: () => extractionDryRun(system, objects, scope),
    enabled: !!system && objects.length > 0,
  });
  const available = q.data?.delta.available === true;
  return { delta: available && (choice ?? true), setDelta: setChoice, q, available };
}

type Table = DryRun["tables"][number];

/** `compact` keeps the choice and one count line, for schedule forms where the table would crowd the form. */
export function PullMode({ pull, compact = false }: { pull: ReturnType<typeof usePullMode>; compact?: boolean }) {
  const { delta, setDelta, q, available } = pull;
  const d = q.data;
  const noBase = t("Run a full pull first. A changes-only pull builds on it.");
  const deltaTip = available ? t("Reads only the records SAP changed since the last completed pull. Much faster.") : d?.delta.reason ? `${d.delta.reason} ${noBase}` : noBase;
  const cols: Column<Table>[] = [
    { key: "table", label: t("Table"), render: (r) => <FieldChip code={r.table} description={r.objects.map(moduleText).join(", ")} />, sort: (r) => r.table },
    { key: "rows", label: t("Rows"), align: "end", render: (r) => (r.rows === null ? t("Not counted") : formatInt(r.rows)), sort: (r) => r.rows ?? -1 },
  ];
  return (
    <div className="rn-stack" data-testid="pull-mode">
      <div className="mx-field">
        <span className="mx-field-l" aria-hidden>{t("Pull")}</span>
        <div className="mx-mode" role="radiogroup" aria-label={t("Pull")}>
          <button type="button" role="radio" aria-checked={!delta} className="mx-mode-b" data-on={!delta ? "" : undefined} title={t("Reads every record of the chosen objects. Use it for the first pull or to rebuild the base.")} onClick={() => setDelta(false)}>{t("Full pull")}</button>
          <button type="button" role="radio" aria-checked={delta} className="mx-mode-b" data-on={delta ? "" : undefined} disabled={!available} title={deltaTip} onClick={() => setDelta(true)}>{t("Changes since last pull")}</button>
        </div>
      </div>
      {!d && !q.isError && !q.isFetching ? <p className="mx-muted">{t("Pick an object to see what the pull reads.")}</p> : null}
      {q.isFetching && !d ? <Skeleton lines={2} label={t("Working out what the pull reads")} /> : null}
      {q.isError ? <p className="mx-muted" role="status">{t("What the pull reads could not be worked out, so it reads in full.")}</p> : null}
      {d && !available ? <p className="mx-muted" data-testid="pull-base-hint">{noBase}</p> : null}
      {d && compact ? (
        <p className="mx-muted" role="status" data-testid="pull-says">
          {delta ? t("Changes only. Reads far fewer than the {rows} rows in the tables.", { rows: formatInt(d.total_rows) }) : t("Full pull of {rows} rows, about {time}.", { rows: formatInt(d.total_rows), time: formatDuration(d.seconds * 1000) })}
        </p>
      ) : null}
      {d && !compact ? (
        <>
          <p className="mx-muted" role="status" data-testid="pull-says">
            {delta
              ? `${d.delta.since ? t("Changes since {when}.", { when: when(d.delta.since) }) : ""} ${d.delta.reason}`.trim()
              : available ? t("Reads every record of the chosen objects.") : d.delta.reason}
          </p>
          <dl className="mx-tiles">
            <StatTile label={t("Objects")} value={formatInt(d.objects.length)} />
            <StatTile label={t("Rows in the tables")} value={formatInt(d.total_rows)} note={delta ? t("A changes-only pull reads far fewer") : d.unknown_tables ? t("{n, plural, one {# table not counted} other {# tables not counted}}", { n: d.unknown_tables }) : undefined} />
            <StatTile label={t("Expected time in full")} value={formatDuration(d.seconds * 1000)} note={d.rate_basis === "measured" ? t("From earlier pulls") : t("Assumed rate")} />
          </dl>
          <DataTable columns={cols} rows={d.tables} rowKey={(r) => r.table} label={t("Tables the pull reads")} height={200} />
        </>
      ) : null}
    </div>
  );
}
