"use client";

import { useState, type FormEvent } from "react";
import { t } from "@/lib/v2/i18n";
import { Button, EmptyState, Input } from "@/ui/kit";
import { Message } from "@/ui/kit/aletheia/Message";
import type { ChatMessage } from "@/ui/kit/AletheiaSheet";
import "./mobile.css";

/** Phone Aletheia: the conversation scrolls, suggested questions sit under it and the compose bar stays at the bottom with Ask as the one primary button. */
export function MobileAletheia({ label, thread, suggestions, onAsk }: { label: string; thread: ChatMessage[]; suggestions: string[]; onAsk: (q: string) => void }) {
  const [draft, setDraft] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const q = draft.trim();
    if (!q) return;
    onAsk(q);
    setDraft("");
  };
  return (
    <div className="mx-m" data-testid="mobile-aletheia">
      <h1 className="mx-m-title">{t("Aletheia")}</h1>
      <p className="mx-muted">{label}</p>
      <div className="mx-m-chat" role="log" aria-label={t("Conversation with Aletheia")}>
        {thread.length === 0 ? <EmptyState heading={t("Nothing asked yet")} body={t("Pick a suggested question or write your own below.")} /> : thread.map((m) => <Message key={m.id} m={m} evidenceLabel={t("Evidence")} onAsk={onAsk} />)}
      </div>
      <div className="mx-m-chips" role="group" aria-label={t("Suggested questions")}>
        {suggestions.map((s) => <button key={s} type="button" className="mx-chip-btn" data-tone="aletheia" title={t("Ask this question")} onClick={() => onAsk(s)}>{s}</button>)}
      </div>
      <form className="mx-m-compose" onSubmit={submit}>
        <Input aria-label={t("Your question")} title={t("Write a question for Aletheia")} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={suggestions[0]} />
        <Button type="submit" variant="primary" tone="aletheia" title={draft.trim() ? t("Send the question to Aletheia") : t("Type a question first.")} disabled={!draft.trim()}>{t("Ask")}</Button>
      </form>
    </div>
  );
}
