"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getFindings } from "@/lib/api/v2/findings";
import { useFixture } from "@/lib/api/v2/fixture";
import { getGroups, postAcceptAll, postSetValue } from "@/lib/api/v2/work";
import { isDenied } from "@/lib/v2/denied";
import { whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Confirm, DeniedState, EmptyState, ErrorState, Field, FieldChip, Input, PageHeader, Skeleton, useAletheia } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { IntelFindingCard } from "@/ui/screens/work/findingIntel";
import { fieldText, groupHint, sevLabel, sevOf, useDo } from "@/ui/screens/work/shared";
import "./mobile.css";

/** One finding on a phone: the rule, how far it reaches, the suggested value prefilled, and one primary action. Read from the findings and groups the desktop board uses. */
export function MobileFinding({ id }: { id: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const run = useDo();
  const crumbs = useCrumbs();
  const chat = useAletheia();
  const findings = useQuery({ queryKey: ["v2", "mobile-finding", fx, "list"], queryFn: () => getFindings({}), retry: false });
  const groups = useQuery({ queryKey: ["v2", "mobile-finding", fx, "groups"], queryFn: () => getGroups({}), retry: false });
  const [typed, setTyped] = useState<string | null>(null);
  const [ask, setAsk] = useState(false);

  const err = findings.error ?? groups.error;
  if (isDenied(err)) return <DeniedState />;
  if (findings.isLoading || groups.isLoading) return <Skeleton lines={6} label={t("Loading the finding")} />;
  if (err) return <ErrorState heading={t("The finding could not be loaded")} retryLabel={t("Try again")} onRetry={() => { void findings.refetch(); void groups.refetch(); }} />;
  const f = findings.data?.findings.find((x) => x.id === id);
  if (!f) return <EmptyState heading={t("This finding is no longer open")} body={t("It may have been fixed, or the link is old.")} action={<Button href="/work/findings" title={t("Open all findings")}>{t("Open all findings")}</Button>} />;
  const g = groups.data?.groups.find((x) => x.check_id === f.check_id) ?? null;
  const suggested = g?.suggested_value ?? "";
  const value = typed ?? suggested;
  const field = g?.field ?? null;
  const reach = f.total_count ? Math.round((f.affected_count / f.total_count) * 100) : null;

  const accept = () => { setAsk(false); void run(() => postAcceptAll(f.check_id, f.version_id), (r) => t("{n} records fixed.", { n: whole(r.accepted ?? r.updated ?? 0) })); };
  const save = () => void run(() => postSetValue(f.check_id, value, true, f.version_id), (r) => t("{n} records fixed.", { n: whole(r.updated ?? r.accepted ?? 0) }));

  return (
    <div className="mx-m" data-testid="mobile-finding">
      <PageHeader crumbs={crumbs("work", f.business_name || f.check_id || id)} title={f.business_name || f.remediation_text || f.check_id} />
      <section aria-label={t("Finding")}>
        <IntelFindingCard versionId={f.version_id || null} checkId={f.check_id} id={f.check_id} sev={sevOf(f.severity)} sevLabel={sevLabel(f.severity)} title={f.business_name || f.remediation_text || f.check_id}
          reach={`${t("{a} of {b} records fail this rule", { a: whole(f.affected_count), b: whole(f.total_count ?? 0) })}${reach === null ? "" : ` (${reach}%)`}`}
          facts={[{ label: t("Field"), value: field ? <FieldChip code={field} description={fieldText(field)} /> : null }, { label: t("Fix"), value: f.remediation_text }]} />
      </section>
      {g ? (
        <section className="mx-m-card" aria-label={t("Fix")}>
          <Field label={t("Value to write")} hint={groupHint(g) ?? t("No suggestion yet. Type the value to write.")}>
            <Input value={value} title={t("The value written to every failing record")} onChange={(e) => setTyped(e.target.value)} />
          </Field>
        </section>
      ) : <p className="mx-muted">{t("This rule has no group fix. Open the findings board to work on single records.")}</p>}
      <div className="mx-m-bar">
        {g && suggested ? <Button variant="primary" size="xl" title={t("Accept the suggested value for every failing record")} onClick={() => setAsk(true)}>{t("Accept the suggestion")}</Button> : null}
        {g ? <Button variant={suggested ? "secondary" : "primary"} size={suggested ? undefined : "xl"} title={value.trim() ? t("Write the value above to every blank failing record") : t("Type the value to write first.")} disabled={!value.trim()} onClick={save}>{t("Save this value")}</Button> : null}
        <Button variant="ghost" tone="aletheia" title={t("Ask Aletheia about this finding")} onClick={() => chat.ask(t("Why does {rule} fail?", { rule: f.business_name || f.check_id }))}>{t("Ask Aletheia")}</Button>
      </div>
      <Confirm open={ask} title={t("Accept the suggestion?")} confirmLabel={t("Accept")} cancelLabel={t("Cancel")} onCancel={() => setAsk(false)} onConfirm={accept}>
        <p>{t("{n} records get {value}.", { n: whole(f.affected_count), value: suggested })}</p>
      </Confirm>
    </div>
  );
}
