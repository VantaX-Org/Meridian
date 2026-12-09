"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { enrol, courseUrl, type MyCertificate } from "@/lib/api/v2/academy";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { certificateBadge, minutesText } from "@/lib/v2/academy-status";
import { refreshAcademy, useMyAcademy } from "@/lib/v2/academy-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, PageHeader, Skeleton, StatTile, useToast, type Column } from "@/ui/kit";
import { CourseCard, ElectiveCard } from "./parts/CourseCard";
import { useCertActions } from "./util";
import "./learn.css";

export function LearnHome() {
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const qc = useQueryClient();
  const toast = useToast();
  const q = useMyAcademy();
  const act = useCertActions();
  const add = useMutation({ mutationFn: (code: string) => enrol(code), onSuccess: () => { void refreshAcademy(qc); toast(t("Added to your learning."), "good"); }, onError: () => toast(t("Could not add this course."), "bad") });
  const crumbs = [{ label: t("Home"), href: href("/") }, { label: t("Learning") }];
  const d = q.data;
  const required = d?.courses.filter((c) => c.required) ?? [];
  const mine = d?.courses.filter((c) => !c.required) ?? [];
  const next = required.find((c) => c.status !== "passed" && c.next) ?? mine.find((c) => c.status !== "passed" && c.next);
  const resume = next?.next ? href(`/learn/${courseUrl(next.code)}/${next.next.module_key}`) : undefined;
  const header = (
    <PageHeader crumbs={crumbs} title={t("Learning")} lead={d ? t("Your path: {label}", { label: d.path.label }) : undefined}
      actions={resume ? <Button variant="primary" href={resume} title={t("Continue where you stopped")}>{t("Resume")}</Button> : undefined} />
  );
  if (q.isLoading) return <div className="mx-col">{header}<Skeleton lines={6} label={t("Loading your learning")} /></div>;
  if (q.isError || !d) return <div className="mx-col">{header}<ErrorState heading={t("Learning could not load")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></div>;
  const left = required.reduce((n, c) => n + (c.status === "passed" ? 0 : c.minutes_left), 0);
  const due = required.filter((c) => c.status !== "passed" && c.due_at).map((c) => c.due_at as string).sort()[0];
  const modulesDone = required.reduce((n, c) => n + c.modules_done, 0);
  const modulesAll = required.reduce((n, c) => n + c.modules_total, 0);
  const pct = d.path.required_total ? Math.round((d.path.required_passed / d.path.required_total) * 100) : 0;
  const open = d.electives.filter((e) => !d.courses.some((c) => c.code === e.code));
  const cols: Column<MyCertificate>[] = [
    { key: "title", label: t("Certificate"), render: (c) => c.title },
    { key: "serial", label: t("Serial"), render: (c) => <span className="mx-num">{c.serial}</span> },
    { key: "issued", label: t("Issued"), render: (c) => formatDate(c.issued_at, "date") },
    { key: "expires", label: t("Expires"), render: (c) => (c.expires_at ? formatDate(c.expires_at, "date") : t("Never")) },
    { key: "status", label: t("Status"), render: (c) => { const b = certificateBadge(c.status); return <Badge tone={b.tone}>{b.word}</Badge>; } },
    { key: "act", label: t("Download"), render: (c) => <Button variant="ghost" title={t("Download this certificate as a PDF")} onClick={() => void act.download(c)}>{t("Download PDF")}</Button> },
  ];
  return (
    <div className="mx-col">
      {header}
      <dl className="mx-tiles">
        <StatTile label={t("Required passed")} value={t("{p} of {n}", { p: d.path.required_passed, n: d.path.required_total })} />
        <StatTile label={t("Modules done")} value={t("{p} of {n}", { p: modulesDone, n: modulesAll })} />
        <StatTile label={t("Time left")} value={minutesText(left)} />
        <StatTile label={t("Next due")} value={due ? formatDate(due, "date") : t("Nothing due")} />
      </dl>
      <span className="mx-bar" role="img" aria-label={t("{p} percent of your required courses passed", { p: pct })}><span data-k="pass" style={{ inlineSize: `${pct}%` }} /></span>
      <section className="lr-stack" aria-labelledby="lr-req">
        <h2 id="lr-req">{t("Required")}</h2>
        {required.length ? <div className="lr-grid">{required.map((c) => <CourseCard key={c.code} course={c} href={href(`/learn/${courseUrl(c.code)}`)} />)}</div> : <EmptyState heading={t("Nothing is required of you yet")} />}
      </section>
      {mine.length || open.length ? (
        <section className="lr-stack" aria-labelledby="lr-el">
          <h2 id="lr-el">{t("Electives")}</h2>
          <div className="lr-grid">
            {mine.map((c) => <CourseCard key={c.code} course={c} href={href(`/learn/${courseUrl(c.code)}`)} />)}
            {open.map((e) => <ElectiveCard key={e.code} elective={e} href={href(`/learn/${courseUrl(e.code)}`)} busy={add.isPending} onAdd={() => add.mutate(e.code)} />)}
          </div>
        </section>
      ) : null}
      <Card title={t("Certificates")} action={d.certificates.length ? <Button variant="ghost" href={href("/learn/certificates")} title={t("See all your certificates")}>{t("See all")}</Button> : undefined}>
        {d.certificates.length ? <DataTable label={t("Your certificates")} rows={d.certificates} rowKey={(c) => c.id} height={Math.min(8, d.certificates.length + 1) * 48} columns={cols} /> : <EmptyState heading={t("No certificates yet")} body={t("Pass a final assessment and your certificate appears here.")} />}
      </Card>
    </div>
  );
}
