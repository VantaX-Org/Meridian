"use client";

import { useState, type ReactNode } from "react";
import { t } from "@/lib/v2/i18n";
import { useAletheiaIfAny } from "./aletheia";
import { AletheiaMarkImg } from "./Evidence";
import "./dask.css";

/**
 * Design D side card: Aletheia scoped to the open screen. Prompts come from the screen's registered scope; each one and the
 * Ask box send the question to the shared chat, which opens with the answer and its evidence. `children` is the screen's own read.
 */
export function DAsk({ scope, children }: { scope: string; children?: ReactNode }) {
  const chat = useAletheiaIfAny();
  const [q, setQ] = useState("");
  const prompts = chat?.scope?.suggestions ?? [];
  const send = (text: string) => { if (text.trim() && chat) { chat.ask(text.trim()); setQ(""); } };
  return (
    <aside className="mx-dask" aria-label={t("Aletheia")}>
      <header className="mx-dask-h"><AletheiaMarkImg /><div><h2>{t("Aletheia")}</h2><p>{t("Scoped to {scope}", { scope })}</p></div></header>
      {children ? <div className="mx-dask-body">{children}</div> : null}
      {prompts.length ? (
        <ul className="mx-dask-acts" aria-label={t("Questions to ask")}>
          {prompts.map((p) => <li key={p}><button type="button" title={t("Ask Aletheia: {q}", { q: p })} onClick={() => send(p)}>{p}</button></li>)}
        </ul>
      ) : null}
      <form className="mx-dask-ask" onSubmit={(e) => { e.preventDefault(); send(q); }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} aria-label={t("Ask Aletheia")} placeholder={t("Ask about this screen")} />
        <button type="submit" disabled={!q.trim() || !chat} title={t("Send the question to Aletheia")}>{t("Ask")}</button>
      </form>
    </aside>
  );
}

/** The design D row: two content cards and the Aletheia card (398px), stacking under 64rem. */
export function DGrid({ children }: { children: ReactNode }) {
  return <div className="mx-dgrid">{children}</div>;
}
