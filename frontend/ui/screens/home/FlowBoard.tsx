"use client";

import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { downloadWorkbook, startObjects, type PortfolioRow } from "@/lib/api/next/portfolio";
import { t } from "@/lib/v2/i18n";
import { DASH, int } from "@/lib/v2/score";
import { Button, useToast } from "@/ui/kit";
import { objectPath } from "./links";

/** The six Flowboard columns, in the order an object moves through them. */
export type BoardCol = "pull" | "export" | "fix" | "import" | "score" | "load";
export const BOARD_COLS: BoardCol[] = ["pull", "export", "fix", "import", "score", "load"];

export const colLabel = (c: BoardCol): string =>
  c === "pull" ? t("Pull") : c === "export" ? t("Export to Excel") : c === "fix" ? t("Fix") : c === "import" ? t("Import") : c === "score" ? t("Re-score") : t("Load");

/**
 * The column of one object, read only from its portfolio row: a clean step splits on whether the workbook has
 * gone out yet (cycle.downloaded_at), so nothing is guessed.
 */
export function colOf(r: Pick<PortfolioRow, "step" | "cycle">): BoardCol {
  switch (r.step) {
    case "clean": return r.cycle?.downloaded_at ? "fix" : "export";
    case "upload": return "import";
    case "score": return "score";
    case "compare": return "load";
    default: return "pull";
  }
}

export type CardStatus = "none" | "held" | "ready";
export const statusOf = (n: number | null): CardStatus => (n === null ? "none" : n >= 85 ? "ready" : "held");
const statusText = (s: CardStatus): string => (s === "ready" ? t("Ready, 85 or more") : s === "held" ? t("Held under 85") : t("Not scored yet"));
const TONE: Record<CardStatus, "go" | "watch" | "none"> = { ready: "go", held: "watch", none: "none" };

const actionText = (c: BoardCol): string =>
  c === "pull" ? t("Pull data") : c === "export" ? t("Export workbook") : c === "fix" ? t("Open fixes") : c === "import" ? t("Import workbook") : c === "score" ? t("Re-score") : t("Load to target");

function Spark({ values, label }: { values: number[]; label: string }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values, 60), hi = Math.max(...values, 100);
  const pts = values.map((v, i) => `${(i * 100) / (values.length - 1)},${30 - ((v - lo) * 28) / (hi - lo || 1)}`).join(" ");
  const y = (g: number) => 30 - ((g - lo) * 28) / (hi - lo || 1);
  return (
    <svg className="mx-fb-spark" viewBox="0 0 100 32" preserveAspectRatio="none" role="img" aria-label={label}>
      <line x1="0" x2="100" y1={y(85)} y2={y(85)} data-gate="85" />
      <line x1="0" x2="100" y1={y(70)} y2={y(70)} data-gate="70" />
      <polyline points={pts} />
    </svg>
  );
}

/** Where every licensed object is in the clean cycle: one column per step, one card per object, one action per card. */
export function FlowBoard({ rows, systems, sysName, href }: {
  rows: PortfolioRow[];
  systems: readonly { id: string; name: string }[];
  sysName: Map<string, string>;
  href: (p: string) => string;
}) {
  const toast = useToast();
  const qc = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const by = new Map<BoardCol, PortfolioRow[]>(BOARD_COLS.map((c) => [c, []]));
  for (const r of rows) by.get(colOf(r))?.push(r);
  // Lowest score first in each column: the object furthest from the gate leads.
  for (const list of by.values()) list.sort((a, b) => (a.composite_score ?? -1) - (b.composite_score ?? -1));

  const run = async (key: string, fn: () => Promise<unknown>, ok: string, bad: string) => {
    setBusy(key);
    try { await fn(); toast(ok, "good"); void qc.invalidateQueries({ queryKey: ["next", "portfolio"] }); } catch { toast(bad, "bad"); } finally { setBusy(null); }
  };

  const action = (c: BoardCol, r: PortfolioRow, primary: boolean) => {
    const key = r.module + r.system_id;
    const variant = primary ? "primary" : "secondary";
    const obj = objectPath(r, systems);
    if (c === "pull") return <Button variant={variant} disabled={busy === key} onClick={() => void run(key, () => startObjects([r.module]), t("{object} queued for a new pull.", { object: r.label }), t("The pull could not be started."))}>{actionText(c)}</Button>;
    if (c === "export") return <Button variant={variant} disabled={busy === key || !r.version_id} onClick={() => void run(key, () => downloadWorkbook(r), t("Workbook for {object} downloaded.", { object: r.label }), t("The workbook could not be downloaded."))}>{actionText(c)}</Button>;
    if (c === "fix") return <Button variant={variant} href={href(`${obj}/clean`)}>{actionText(c)}</Button>;
    if (c === "import") return <Button variant={variant} href={href(`${obj}/clean?step=import`)}>{actionText(c)}</Button>;
    if (c === "score") return <Button variant={variant} href={href(obj)}>{actionText(c)}</Button>;
    return <Button variant={variant} href={href("/load")}>{actionText(c)}</Button>;
  };

  return (
    <section className="mx-fb" aria-label={t("Clean cycle board")}>
      <div className="mx-fb-cols">
        {BOARD_COLS.map((c, i) => {
          const list = by.get(c) ?? [];
          return (
            <div key={c} className="mx-fb-col" role="group" aria-label={t("{step}, {n} objects", { step: colLabel(c), n: list.length })}>
              <div className="mx-fb-colh">
                <span className="mx-fb-num" aria-hidden="true">{i + 1}</span>
                <span className="mx-fb-name">{colLabel(c)}</span>
                <span className="mx-fb-count">{list.length}</span>
              </div>
              {list.length ? list.map((r, k) => {
                const st = statusOf(r.composite_score);
                const sys = r.system_id ? sysName.get(r.system_id) : undefined;
                return (
                  <article key={r.module + r.system_id} className="mx-fb-card" data-testid="board-card" data-col={c}>
                    <Link className="mx-fb-title" href={href(objectPath(r, systems))}>{r.label}</Link>
                    {sys ? <span className="mx-fb-sys">{sys}</span> : null}
                    <div className="mx-fb-score">
                      <span className="mx-fb-dqs" data-tone={TONE[st]}>{r.composite_score === null ? DASH : int(r.composite_score)}</span>
                      <span className="mx-fb-unit">{t("DQS")}</span>
                      <Spark values={(r.trend ?? []).filter((v): v is number => typeof v === "number")} label={t("Score over the last {n} runs", { n: (r.trend ?? []).length })} />
                    </div>
                    <span className="mx-home-pill" data-tone={TONE[st]}>{statusText(st)}</span>
                    {action(c, r, k === 0)}
                  </article>
                );
              }) : <p className="mx-fb-empty">{t("No object on this step.")}</p>}
            </div>
          );
        })}
      </div>
    </section>
  );
}
