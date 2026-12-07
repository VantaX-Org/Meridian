"use client";

import { useCrumbs } from "@/ui/screens/flow";
import { AdminBoard } from "./AdminBoard";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Card, EmptyState, PageHeader } from "@/ui/kit";
import { ApiKeysPanel, CustomObjectsPanel, DiagnosticsPanel, LicencePanel, SigninsPanel } from "./AdminPanels";
import { canAny, useCan, useSectionChat } from "./common";
import { SECTIONS, isSection } from "./sections";

/** The sections this viewer may open, grouped in the order they are registered. */
export function Admin() {
  const crumbs = useCrumbs();
  useInterfaceLang();
  const fx = useFixture();
  const can = useCan();
  const open = Object.values(SECTIONS).filter((s) => canAny(can, s.needs));
  const groups = [...new Set(open.map((s) => s.group()))];
  useSectionChat("index", t("Administration"), [
    t("You can open {n} of {total} administration sections.", { n: open.length, total: Object.keys(SECTIONS).length }),
  ], [t("What can I administer?")]);
  return (
    <div className="mx-col">
      <PageHeader crumbs={crumbs("admin")} variant="stage" title={t("Administration")} context={t("People, tenant settings and integrations.")}
        lead={t("You can open {n} of {total} sections.", { n: open.length, total: Object.keys(SECTIONS).length })} />
      {open.length === 0 ? (
        <EmptyState heading={t("You have no administration access")} body={t("Ask a tenant administrator for access to the sections you need.")} />
      ) : (
        <>
          <AdminBoard />
          <SigninsPanel />
          <CustomObjectsPanel />
          <DiagnosticsPanel />
          <ApiKeysPanel />
          <LicencePanel />
          <Card title={t("Everything in Administration")} sub={t("{n} of {total} sections open to you", { n: open.length, total: Object.keys(SECTIONS).length })}>
            <div className="ab-dir">
              {groups.map((g) => (
                <section key={g} aria-label={g}>
                  <h3>{g}</h3>
                  <ul className="mx-linkgrid">
                    {open.filter((s) => s.group() === g).map((s) => (
                      <li key={s.slug}>
                        <a href={withFixture(`/admin/${s.slug}`, fx)}><strong>{s.label()}</strong></a>
                        <p className="mx-muted">{s.lead()}</p>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          </Card>
        </>
      )}
    </div>
  );
}

/** One section by slug; an unknown slug or a missing permission shows an honest empty state. */
export function AdminSectionScreen({ slug }: { slug: string }) {
  useInterfaceLang();
  const can = useCan();
  const fx = useFixture();
  if (!isSection(slug)) return <EmptyState heading={t("There is no such section")} body={t("Pick one from the administration index.")} action={<Button href={withFixture("/admin", fx)}>{t("Open administration")}</Button>} />;
  const s = SECTIONS[slug];
  if (!canAny(can, s.needs)) return <EmptyState heading={t("You do not have access to {section}", { section: s.label() })} body={t("Ask a tenant administrator for access.")} />;
  const Screen = s.Screen;
  return <Screen />;
}
