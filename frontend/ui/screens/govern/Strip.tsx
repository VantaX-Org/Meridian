"use client";

import { t } from "@/lib/v2/i18n";
import { AletheiaInline, type InlineAction } from "@/ui/kit";
import { useAletheiaIfAny } from "@/ui/kit/aletheia";

/** The Aletheia strip under a Govern stage header: one sentence built by the screen from live fields, plus its actions. */
export function GovernStrip({ line, empty, actions }: { line: string | null; empty: string; actions: InlineAction[] }) {
  const chat = useAletheiaIfAny();
  return (
    <AletheiaInline variant="strip" title={t("Aletheia")} scope="" question={null} answer={line ? [line] : []} empty={empty}
      evidenceLabel={t("Evidence")} evidence={[]} actions={actions}
      askLabel={t("Ask Aletheia")} askPlaceholder={t("Ask about this screen")} askButton={t("Ask")} onAsk={(q) => chat?.ask(q)} />
  );
}
