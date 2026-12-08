"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { getSuggestions } from "@/lib/api/v2/assistant";
import { useFixture } from "@/lib/api/v2/fixture";
import { getObjectsMonitor } from "@/lib/api/v2/run-ops";
import { isForbidden } from "@/lib/v2/denied";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Card, DeniedState, EmptyState, ErrorState, Input, PageHeader, Select, Skeleton, usePhone, useAletheia, useAletheiaScope } from "@/ui/kit";
import { Message } from "@/ui/kit/aletheia/Message";
import { TrendArea } from "@/ui/kit/TrendArea";
import { BarList } from "@/ui/kit/BarList";
import { useCrumbs } from "@/ui/screens/flow";
import { MobileAletheia } from "@/ui/screens/mobile/MobileAletheia";

/**
 * Aletheia as a full page: a stage header, a scope bar (whole estate or one object), suggested questions read from the
 * backend, the conversation with its evidence, and a canvas that draws the chart of the latest answer.
 */
export function AletheiaPage() {
  useInterfaceLang();
  const crumbs = useCrumbs();
  const phone = usePhone();
  const f = useFixture();
  const { thread, ask, setOpen, open } = useAletheia();
  const [module, setModule] = useState("");
  const [draft, setDraft] = useState("");
  const objects = useQuery({ queryKey: ["v2", "aletheia", f, "objects"], queryFn: getObjectsMonitor, retry: false });
  const mods = useMemo(() => [...new Set((objects.data?.objects ?? []).map((o) => o.module))].sort(), [objects.data]);
  const sug = useQuery({ queryKey: ["v2", "aletheia", f, "suggestions", module], queryFn: () => getSuggestions(module ? { module } : {}), retry: false });
  const fallback = [t("What is holding back my readiness score?"), t("Which rule fails the most records?")];
  const suggestions = sug.data?.length ? sug.data : fallback;
  const label = module ? t("Asking about {screen}", { screen: module }) : t("Asking about the whole estate");
  useAletheiaScope({ key: `aletheia-page/${module || "all"}`, label, suggestions: fallback, context: module ? { module } : {} });
  // The page draws the conversation itself, so the shell sheet stays shut.
  useEffect(() => { if (open) setOpen(false); }, [open, setOpen]);

  const answers = thread.filter((m) => m.role === "aletheia");
  const last = [...answers].reverse().find((m) => m.chart?.data.length);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const q = draft.trim();
    if (!q) return;
    ask(q);
    setDraft("");
  };
  const denied = isForbidden(objects.error);
  if (phone) return denied ? <DeniedState /> : <MobileAletheia label={label} thread={thread} suggestions={suggestions} onAsk={ask} />;
  return (
    <>
      <PageHeader crumbs={crumbs("insights", t("Aletheia"))} variant="stage" title={t("Aletheia")}
        context={label}
        lead={t("Ask in plain words. Every answer shows the rules and records it was read from.")}
        visual={<span className="mx-muted">{t("{n} questions this session", { n: thread.filter((m) => m.role === "user").length })}</span>} />
      {denied ? <DeniedState /> : (
        <div className="mx-col">
          <Card title={t("Scope")} sub={t("Pick one object, or leave it on the whole estate.")}>
            {objects.isLoading ? <Skeleton lines={1} label={t("Loading objects")} /> : objects.isError ? (
              <ErrorState heading={t("The objects could not be loaded")} retryLabel={t("Try again")} onRetry={() => void objects.refetch()} />
            ) : (
              <Select aria-label={t("Object to ask about")} title={t("Limit the questions to one object")} value={module} onChange={(e) => setModule(e.target.value)}
                options={[{ value: "", label: t("Whole estate") }, ...mods.map((m) => ({ value: m, label: m }))]} />
            )}
          </Card>
          <Card title={t("Conversation")} sub={label}>
            <div className="mx-thread" role="log" aria-label={t("Conversation with Aletheia")}>
              {thread.length === 0 ? <EmptyState heading={t("Nothing asked yet")} body={t("Pick a suggested question or write your own below.")} /> : thread.map((m) => (
                <Message key={m.id} m={m} evidenceLabel={t("Evidence")} onAsk={ask} />
              ))}
            </div>
            <div className="mx-chips" role="group" aria-label={t("Suggested questions")}>
              {suggestions.map((s) => <button key={s} type="button" className="mx-chip-btn" data-tone="aletheia" title={t("Ask this question")} onClick={() => ask(s)}>{s}</button>)}
            </div>
            <form className="mx-compose" onSubmit={submit}>
              <Input aria-label={t("Your question")} title={t("Write a question for Aletheia")} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={suggestions[0]} />
              <Button type="submit" variant="primary" tone="aletheia" title={draft.trim() ? t("Send the question to Aletheia") : t("Type a question first.")} disabled={!draft.trim()}>{t("Ask")}</Button>
            </form>
          </Card>
          <Card title={t("Canvas")} sub={t("The chart of the latest answer.")}>
            {!last?.chart ? <EmptyState heading={t("No chart yet")} body={t("Ask for a trend or a ranking and the chart is drawn here.")} /> : last.chart.kind === "line"
              ? <TrendArea label={t("Latest answer")} emptyLabel={t("No points to draw")} points={last.chart.data.map((d) => ({ axis: d.label, title: d.label, value: d.value }))} />
              : <BarList label={t("Latest answer")} items={last.chart.data.map((d) => ({ id: d.label, label: d.label, value: d.value }))} />}
          </Card>
        </div>
      )}
    </>
  );
}
