"use client";
import { useState, type ReactNode } from "react";
import Link from "next/link";
import "./aletheiainline.css";

export interface InlineAction { id: string; label: string; href?: string; onClick?: () => void; title: string }
export interface InlineEvidence { id: string; label: string; href?: string }
export interface AletheiaInlineProps {
  title: string;
  scope: string;
  question: string | null;
  /** Answer paragraphs, built by the screen from real fields. Empty means there is nothing to say yet. */
  answer: ReactNode[];
  empty: string;
  /** Bar list or any small chart the screen draws under the answer. */
  children?: ReactNode;
  evidenceLabel: string;
  evidence: InlineEvidence[];
  actions: InlineAction[];
  askLabel: string;
  askPlaceholder: string;
  askButton: string;
  onAsk: (q: string) => void;
  /** "strip" is the one-line band under a page header: scope, first answer line and the actions, without the ask box. */
  variant?: "strip";
}

/** The inline Aletheia panel the D mock puts beside a screen: question, answer with the facts under it, evidence chips, actions and an ask box. The text is the screen's own; asking opens the shared chat. */
export function AletheiaInline(p: AletheiaInlineProps) {
  const [q, setQ] = useState("");
  const send = () => { const v = q.trim(); if (v) { p.onAsk(v); setQ(""); } };
  if (p.variant === "strip") {
    return (
      <aside className="mx-ali" data-variant="strip" aria-label={p.title}>
        <span className="mx-ali-tag">{p.title}</span>
        <p className="mx-ali-a">{p.answer[0] ?? p.empty}</p>
        {p.actions.length ? (
          <div className="mx-ali-act">
            {p.actions.map((a) => a.href
              ? <Link key={a.id} href={a.href} className="mx-ali-btn" title={a.title}>{a.label}</Link>
              : <button key={a.id} type="button" className="mx-ali-btn" title={a.title} onClick={a.onClick}>{a.label}</button>)}
          </div>
        ) : null}
      </aside>
    );
  }
  return (
    <aside className="mx-ali" aria-label={p.title}>
      <header className="mx-ali-h"><h2>{p.title}</h2><span>{p.scope}</span></header>
      <div className="mx-ali-b">
        {p.question ? <p className="mx-ali-q">{p.question}</p> : null}
        {p.answer.length ? p.answer.map((a, i) => <p key={i} className="mx-ali-a">{a}</p>) : <p className="mx-ali-a">{p.empty}</p>}
        {p.children ? <div className="mx-ali-bars">{p.children}</div> : null}
        {p.evidence.length ? (
          <div className="mx-ali-ev"><span>{p.evidenceLabel}</span>
            <ul>{p.evidence.map((e) => <li key={e.id}>{e.href ? <Link href={e.href}>{e.label}</Link> : e.label}</li>)}</ul>
          </div>
        ) : null}
        {p.actions.length ? (
          <div className="mx-ali-act">
            {p.actions.map((a) => a.href
              ? <Link key={a.id} href={a.href} className="mx-ali-btn" title={a.title}>{a.label}</Link>
              : <button key={a.id} type="button" className="mx-ali-btn" title={a.title} onClick={a.onClick}>{a.label}</button>)}
          </div>
        ) : null}
      </div>
      <form className="mx-ali-ask" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={p.askPlaceholder} aria-label={p.askLabel} />
        <button type="submit" title={p.askLabel} disabled={!q.trim()}>{p.askButton}</button>
      </form>
    </aside>
  );
}
