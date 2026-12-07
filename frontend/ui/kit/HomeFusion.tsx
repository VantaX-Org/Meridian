"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import "./homefusion.css";

/** Pieces of the D Fusion home screen. All text arrives translated through props; the pieces hold no data of their own. */

export type HfTone = "go" | "watch" | "stop";

export interface HfAction { id: string; title: string; sub: string; cta: string; href: string; tip: string; primary?: boolean }

export interface HfMore { all: string; allTip: string; fewer: string; fewerTip: string }

/** The page hero already states the headline, so it only names the section here. The mock shows three next actions; the rest sit behind one Show all button. */
export function HfBriefing({ date, headline, lead, nextTitle, actions, more }: { date: string; headline: string; lead: string; nextTitle: string; actions: HfAction[]; more: HfMore }) {
  const [open, setOpen] = useState(false);
  const shown = open ? actions : actions.slice(0, 3);
  return (
    <section className="mx-hf-brief" aria-label={headline}>
      <p className="mx-hf-date">{date}</p>
      <p className="mx-hf-lead">{lead}</p>
      {actions.length ? (
        <div className="mx-hf-next">
          <h2>{nextTitle}</h2>
          <ol>
            {shown.map((a, i) => (
              <li key={a.id}>
                <span className="mx-hf-n" aria-hidden="true">{i + 1}</span>
                <span><strong>{a.title}</strong><small>{a.sub}</small></span>
                <Link className="mx-btn" data-variant={a.primary ? "primary" : "secondary"} href={a.href} title={a.tip}>{a.cta}</Link>
              </li>
            ))}
          </ol>
          {actions.length > 3 ? (
            <button type="button" className="mx-btn mx-hf-more" data-variant="ghost" data-show-all="" aria-expanded={open} title={open ? more.fewerTip : more.allTip} onClick={() => setOpen((o) => !o)}>
              {open ? more.fewer : more.all}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

export interface HfGateRow { id: string; name: string; now: number; before: number | null; tone: HfTone; delta: string; href: string; tip: string }
export interface HfChip { id: string; label: string; code: string; href: string }

export function HfGates({ title, sub, legendBefore, legendNow, gateLabel, rows, unscoredLabel, unscored, empty }: {
  title: string; sub: string; legendBefore: string; legendNow: string; gateLabel: (n: number) => string;
  rows: HfGateRow[]; unscoredLabel: string; unscored: HfChip[]; empty: string;
}) {
  return (
    <section className="mx-hf-card mx-hf-gates" aria-label={title}>
      <div className="mx-hf-gates-h">
        <h2>{title}</h2>
        <div className="mx-hf-legend" aria-hidden="true">
          <span><i className="mx-hf-dot" />{legendBefore}</span>
          <span><i className="mx-hf-dot" data-now="" />{legendNow}</span>
        </div>
      </div>
      <p className="mx-hf-sub">{sub}</p>
      {rows.length ? (
        <div className="mx-hf-rows">
          <div className="mx-hf-rowhead">
            <span />
            <div className="mx-hf-axis" aria-hidden="true"><span style={{ insetInlineStart: 0 }}>0</span><span style={{ insetInlineStart: "70%" }}>{gateLabel(70)}</span><span style={{ insetInlineStart: "85%" }}>{gateLabel(85)}</span><span style={{ insetInlineStart: "100%", transform: "translateX(-100%)" }}>100</span></div>
            <span /><span />
          </div>
          {rows.map((r) => {
            const lo = r.before === null ? r.now : Math.min(r.before, r.now);
            const hi = r.before === null ? r.now : Math.max(r.before, r.now);
            return (
              <Link key={r.id} className="mx-hf-rowlink" href={r.href} title={r.tip}>
                <span className="mx-hf-name">{r.name}</span>
                <span className="mx-hf-track">
                  {r.before !== null ? <span className="mx-hf-pair" style={{ insetInlineStart: `${lo}%`, inlineSize: `${hi - lo}%` }} /> : null}
                  {r.before !== null ? <span className="mx-hf-mark" style={{ insetInlineStart: `${r.before}%` }} /> : null}
                  <span className="mx-hf-mark" data-now="" data-tone={r.tone} style={{ insetInlineStart: `${r.now}%` }} />
                </span>
                <span className="mx-hf-delta">{r.delta}</span>
                <span className="mx-hf-score" data-tone={r.tone}>{Math.round(r.now)}</span>
              </Link>
            );
          })}
        </div>
      ) : <p className="mx-hf-empty">{empty}</p>}
      {unscored.length ? (
        <div className="mx-hf-unscored">
          <span>{unscoredLabel}</span>
          {unscored.map((c) => <Link key={c.id} className="mx-hf-chip" href={c.href} title={c.label}>{c.label}<code>{c.code}</code></Link>)}
        </div>
      ) : null}
    </section>
  );
}

export interface HfBar { id: string; label: string; value: number; shown: string }

export function HfAletheia({ title, scope, finding, bars, evidence, actions, askPlaceholder, askLabel, onAsk }: {
  title: string; scope: string; finding: string; bars: HfBar[]; evidence: string[];
  actions: { id: string; label: string; href: string; tip: string }[]; askPlaceholder: string; askLabel: string; onAsk: (q: string) => void;
}) {
  const max = Math.max(1, ...bars.map((b) => b.value));
  return (
    <aside className="mx-hf-card mx-hf-ai" aria-label={title}>
      <div className="mx-hf-ai-h"><h2>{title}</h2><small>{scope}</small></div>
      <div className="mx-hf-ai-b">
        <p className="mx-hf-find">{finding}</p>
        {bars.length ? (
          <ul className="mx-hf-bars">
            {bars.map((b) => <li key={b.id}><b title={b.label}>{b.label}</b><i><span style={{ inlineSize: `${(b.value / max) * 100}%` }} /></i><span>{b.shown}</span></li>)}
          </ul>
        ) : null}
        {evidence.length ? <div className="mx-hf-chips">{evidence.map((e) => <span key={e}>{e}</span>)}</div> : null}
        <div className="mx-hf-actions">
          {actions.map((a, i) => <Link key={a.id} className="mx-btn" data-variant="secondary" {...(i === 0 ? { "data-first": "" } : {})} href={a.href} title={a.tip}>{a.label}</Link>)}
        </div>
      </div>
      <form className="mx-hf-ask" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); const q = String(f.get("q") ?? "").trim(); if (q) { onAsk(q); e.currentTarget.reset(); } }}>
        <input name="q" placeholder={askPlaceholder} aria-label={askLabel} title={askLabel} autoComplete="off" />
      </form>
    </aside>
  );
}

export interface HfKpi { id: string; label: string; value: string; note?: string; tone?: "stop"; href: string; seg?: { go: number; watch: number; none: number } }

export function HfKpis({ label, cells }: { label: string; cells: HfKpi[] }) {
  return (
    <div className="mx-hf-kpis" role="group" aria-label={label}>
      {cells.map((c) => (
        <Link key={c.id} className="mx-hf-kpi" href={c.href} title={c.label}>
          <span className="mx-hf-kl">{c.label}</span>
          <span className="mx-hf-kd"><span className="mx-hf-kv" data-tone={c.tone}>{c.value}</span>{c.note ? <span className="mx-hf-kn">{c.note}</span> : null}</span>
          {c.seg ? <span className="mx-hf-seg" aria-hidden="true">{(["go", "watch", "none"] as const).map((k) => c.seg![k] > 0 ? <span key={k} data-k={k} style={{ flex: c.seg![k] }} /> : null)}</span> : null}
        </Link>
      ))}
    </div>
  );
}

export interface HfCard { id: string; name: string; score: number | null; tone: HfTone | "none"; sub: string; who: string | null; cta: string; href: string; tip: string }
export interface HfColumn { id: string; index: number; name: string; cards: HfCard[]; empty: ReactNode }

export function HfCycle({ title, sub, columns, notScored }: { title: string; sub: string; columns: HfColumn[]; notScored: string }) {
  return (
    <section aria-label={title}>
      <div className="mx-hf-cyc-h"><h2>{title}</h2><p>{sub}</p></div>
      <div className="mx-hf-cols">
        {columns.map((c) => (
          <div key={c.id} className="mx-hf-col">
            <header><i>{c.index}</i><b>{c.name}</b><span>{c.cards.length}</span></header>
            {c.cards.length ? c.cards.map((d) => (
              <article key={d.id} className="mx-hf-oc">
                <div className="mx-hf-oc-h">
                  <h3><Link href={d.href} title={d.tip}>{d.name}</Link></h3>
                  <span className="mx-hf-oc-s" data-tone={d.tone}>{d.score === null ? notScored : Math.round(d.score)}</span>
                </div>
                <p className="mx-hf-oc-sub">{d.sub}</p>
                {d.score !== null && d.tone !== "none" ? <div className="mx-hf-oc-r" aria-hidden="true"><span data-tone={d.tone} style={{ inlineSize: `${d.score}%` }} /><u style={{ insetInlineStart: "70%" }} /><u style={{ insetInlineStart: "85%" }} /></div> : null}
                {d.who ? <div className="mx-hf-oc-who">{d.who}</div> : null}
                <Link className="mx-hf-oc-a" href={d.href} title={d.tip}>{d.cta}</Link>
              </article>
            )) : <div className="mx-hf-empty">{c.empty}</div>}
          </div>
        ))}
      </div>
    </section>
  );
}
