"use client";

import { markLessonDone } from "@/lib/preferences";
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useUpdateStatus } from "@/lib/v2/admin-queries";
import { useStatusPage } from "@/lib/v2/enterprise-queries";
import { loadHelp, videoUrl, type HelpChapter } from "@/lib/v2/help";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { overallWord, statusWord } from "@/lib/v2/status";
import { statusOf } from "@/lib/v2/status-vocab";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Input, ShortcutSheet, Skeleton, Timeline, useAletheiaScope } from "@/ui/kit";
import { SetupHead } from "@/ui/screens/setup/SetupHead";
import { glossaryBatchLookup } from "@/lib/api/v2/object-records";
import { readPrefs } from "@/lib/preferences";
import { DiagnosticsPanel } from "@/ui/screens/admin/AdminPanels";
import { v2Download } from "@/lib/api/v2/download";

const matches = (c: HelpChapter, q: string) => {
  const n = q.trim().toLowerCase();
  if (!n) return true;
  return [c.title, c.summary, ...c.captions, ...c.sections.map((s) => `${s.heading} ${s.text}`)].some((x) => x.toLowerCase().includes(n));
};

/** The guide in one place: search the chapters, watch a recording, read what is new, and see whether the platform is working. */
export function Help() {
  useInterfaceLang();
  const q = useQuery({ queryKey: ["help-index"], queryFn: loadHelp, retry: false });
  const status = useStatusPage();
  const update = useUpdateStatus();
  const [find, setFind] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const h = q.data;
  const hits = useMemo(() => (h ? h.chapters.filter((c) => matches(c, find)) : []), [h, find]);
  const chapter = h ? (hits.find((c) => c.id === open) ?? hits[0] ?? null) : null;
  const groups = useMemo(() => {
    const m = new Map<string, HelpChapter[]>();
    for (const c of hits) m.set(c.group, [...(m.get(c.group) ?? []), c]);
    return [...m.entries()];
  }, [hits]);
  const recorded = h ? h.chapters.filter((c) => c.video).length : 0;
  const brief = h ? t("{n} chapters, {v} with a training recording.", { n: h.chapters.length, v: recorded }) : "";

  useAletheiaScope({
    key: "help",
    label: t("Asking about the guide"),
    suggestions: [t("Which chapter covers this screen?"), t("What is new in this release?")],
    answer: () => ({
      text: chapter ? `${chapter.title}. ${chapter.summary}` : t("There is nothing to report here yet."),
      evidence: h ? h.whatsNew.slice(0, 3).map((w) => w.text) : [],
    }),
  });

  if (q.isError) return <ErrorState heading={t("Help could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!h) return <Skeleton lines={8} label={t("Loading help")} />;
  const u = update.data;
  const s = status.data;
  return (
    <>
      <SetupHead at="help" crumb={t("Help and training")} headline={brief} lead={t("Guides, recorded walkthroughs and what changed in this release.")} />
      <Lessons chapters={h.chapters} />
      <Glossary />
      <Card title={t("Shortcuts")} sub={t("Press ? on any screen.")}>
        <ShortcutSheet triggerLabel={t("Show shortcuts")} items={[{ keys: "?", label: t("Show these shortcuts") }, { keys: "Ctrl K", label: t("Search and jump anywhere") }]} />
      </Card>
      <DiagnosticsPanel />
      <Card title={t("Is the platform working")} sub={t("Read from the status page.")} action={<Button href="/status" title={t("Open the full status page")}>{t("Open the status page")}</Button>}>
        {status.isError ? <ErrorState heading={t("The status could not be read")} retryLabel={t("Try again")} onRetry={() => void status.refetch()} /> : !s ? <Skeleton lines={2} label={t("Loading the status")} /> : (
          <ul className="mx-chips" aria-label={t("Services")}>
            <li><Badge tone={statusOf(s.status === "operational" ? "ok" : s.status).tone}>{overallWord(s.status)}</Badge></li>
            {s.components.map((c) => <li key={c.id}>{c.label} <Badge tone={statusOf(c.status).tone}>{statusWord(c.status)}</Badge></li>)}
          </ul>
        )}
      </Card>
      <Card title={t("What is new")} sub={u ? t("Installed {cur}, latest {latest}.", { cur: u.current_version, latest: u.latest_version }) : undefined}>
        {u?.release_notes ? <p>{u.release_notes}</p> : null}
        {h.whatsNew.length ? (
          <Timeline label={t("What is new")} events={h.whatsNew.slice(0, 5).map((w) => ({ id: w.step, at: w.date, title: <><Badge tone="neutral">{w.ref}</Badge> {w.text}</> }))} />
        ) : !u?.release_notes ? <EmptyState heading={t("No release notes yet")} body={t("Notes appear here when a release is published.")} /> : null}
      </Card>
      <Card title={t("The guide")} action={<Button variant="ghost" onClick={() => void v2Download("/docs/user-guide.pdf", undefined, "meridian-user-guide.pdf").catch(() => undefined)} title={t("Download the whole user guide as one PDF")}>{t("Download PDF")}</Button>}>
        <Field label={t("Search the guide")}><Input value={find} onChange={(e) => setFind(e.target.value)} /></Field>
        {hits.length === 0 ? <EmptyState heading={t("No chapter matches")} body={t("Try a shorter word.")} /> : (
          <div className="mx-help-grid">
            <nav aria-label={t("Chapters")}>
              {groups.map(([g, cs]) => (
                <section key={g}>
                  <h3>{g}</h3>
                  <ul>{cs.map((c) => <li key={c.id}><button type="button" aria-current={chapter?.id === c.id ? "true" : undefined} onClick={() => setOpen(c.id)}>{c.title}</button></li>)}</ul>
                </section>
              ))}
            </nav>
            {chapter ? (
              <article aria-label={chapter.title}>
                <h2>{chapter.title}</h2>
                <p>{chapter.summary}</p>
                {chapter.video ? <video controls preload="none" onEnded={() => chapter.video && markLessonDone(chapter.video)} poster={videoUrl(chapter.video, "jpg")} src={videoUrl(chapter.video, "mp4")}><track kind="captions" src={videoUrl(chapter.video, "vtt")} /></video> : null}
                {chapter.sections.map((x, i) => <section key={`${x.heading}${i}`}>{x.heading ? <h3>{x.heading}</h3> : null}<p>{x.text}</p></section>)}
              </article>
            ) : null}
          </div>
        )}
      </Card>
    </>
  );
}

/** The recorded lessons in order, ticked when the video was played to the end (preferences.tours_done). */
function Lessons({ chapters }: { chapters: HelpChapter[] }) {
  const done = readPrefs().tours_done ?? [];
  const rec = chapters.filter((c) => c.video);
  const n = rec.filter((c) => c.video && done.includes(c.video)).length;
  return (
    <Card title={t("Lesson track")} sub={t("{n} of {total} lessons watched", { n, total: rec.length })}>
      {rec.length === 0 ? <EmptyState heading={t("No recorded lessons yet")} /> : (
        <ul className="mx-chips" aria-label={t("Lesson track")}>
          {rec.map((c) => <li key={c.id}><Badge tone={c.video && done.includes(c.video) ? "good" : "neutral"}>{c.video && done.includes(c.video) ? t("Watched") : t("To watch")}</Badge> {c.title}</li>)}
        </ul>
      )}
    </Card>
  );
}

// SAP fields the platform shows most; each is looked up in the glossary, so the words come from the glossary and not from here.
const SAMPLE = ["MARA.MATNR", "MARA.MTART", "KNA1.KUNNR", "LFA1.LIFNR", "T001W.WERKS"];

/** Glossary: business words for SAP field codes, from POST /glossary/batch-lookup. Each code shows its words beside it. */
function Glossary() {
  const [find, setFind] = useState(SAMPLE.join(", "));
  const codes = find.split(/[\s,]+/).map((c) => c.trim().toUpperCase()).filter(Boolean).slice(0, 25);
  const q = useQuery({ queryKey: ["help", "glossary", codes.join(",")], queryFn: () => glossaryBatchLookup(codes), enabled: codes.length > 0, retry: false });
  const look = q.data?.lookup ?? {};
  return (
    <Card title={t("Glossary")} sub={t("Type SAP field codes, separated by commas.")}>
      <Field label={t("Field codes")}><Input value={find} onChange={(e) => setFind(e.target.value)} placeholder={SAMPLE[0]} /></Field>
      {q.isError ? <ErrorState heading={t("The glossary could not be read")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /> : (
        <ul className="mx-chips" aria-label={t("Glossary")}>
          {codes.map((c) => <li key={c}><code>{c}</code> {look[c] ? `${look[c].business_name}${look[c].business_definition ? `. ${look[c].business_definition}` : ""}` : t("No term in the glossary")}</li>)}
        </ul>
      )}
    </Card>
  );
}
