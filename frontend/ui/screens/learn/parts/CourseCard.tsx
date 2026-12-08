"use client";

import type { Elective, MyCourse } from "@/lib/api/v2/academy";
import { courseBadge, minutesText } from "@/lib/v2/academy-status";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card } from "@/ui/kit";

/** What the main button of a course card says and does. */
export function courseAction(c: MyCourse): string {
  if (c.status === "passed") return t("Review");
  if (c.status === "not_started") return t("Start");
  return t("Continue");
}

export function CourseCard({ course: c, href }: { course: MyCourse; href: string }) {
  const b = courseBadge(c.status, c.overdue);
  const pct = c.modules_total ? Math.round((c.modules_done / c.modules_total) * 100) : 0;
  return (
    <Card title={c.title} sub={c.code} action={<Badge tone={b.tone}>{b.word}</Badge>}>
      <div className="lr-card">
        <span className="mx-bar" role="img" aria-label={t("{done} of {total} modules done", { done: c.modules_done, total: c.modules_total })}><span data-k="data" style={{ inlineSize: `${pct}%` }} /></span>
        <p className="mx-muted">
          {t("{done} of {total} modules", { done: c.modules_done, total: c.modules_total })}
          {c.status === "passed" ? "" : `, ${minutesText(c.minutes_left)} ${t("left")}`}
          {c.due_at && c.status !== "passed" ? `, ${t("due {d}", { d: formatDate(c.due_at, "date") })}` : ""}
        </p>
        <Button variant={c.status === "passed" ? "secondary" : "primary"} href={href} title={c.next ? t("Continue with {m}", { m: c.next.title }) : t("Open this course")}>{courseAction(c)}</Button>
      </div>
    </Card>
  );
}

export function ElectiveCard({ elective: e, href, onAdd, busy }: { elective: Elective; href: string; onAdd: () => void; busy?: boolean }) {
  return (
    <Card title={e.title} sub={e.code} action={<Badge tone="neutral">{t("Optional")}</Badge>}>
      <div className="lr-card">
        <p className="mx-muted">{t("{n, plural, one {# module} other {# modules}}", { n: e.modules_total })}, {minutesText(e.minutes)}</p>
        <span className="lr-row">
          <Button variant="secondary" href={href} title={t("Read about this course first")}>{t("Open")}</Button>
          <Button variant="primary" disabled={busy} title={t("Add this course to your learning path")} onClick={onAdd}>{t("Add to my learning")}</Button>
        </span>
      </div>
    </Card>
  );
}
