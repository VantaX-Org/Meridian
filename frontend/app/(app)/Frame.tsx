"use client";

import { useAuroraPrefs } from "@/hooks/use-theme";
import { lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { AuthGuard } from "@/ui/auth/Guard";
import { RequestAccessHost } from "@/ui/auth/RequestAccess";
import { useAuth } from "@/context/auth-context";
import { usePreferencesSync } from "@/hooks/use-preferences";
import { PermissionsProvider } from "@/lib/permissions";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { PATHS } from "@/lib/next/nav-defaults";
import { DemoBar, PageMetaDefaults, EnvBadge, Sheet, Standalone, useDocumentLang } from "@/ui/kit";
import { useRegisteredCommands } from "@/ui/kit/paletteContext";
import { AletheiaDock, AletheiaProvider, AppShell, CommandPalette, phoneTabs, SheetHost, StepUpHost, ToastHost, useAletheia } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Banners, FailedJobLine, HealthWord, usePaletteSearch, ViewAsSheet } from "@/ui/shell/parts";
import { CHORD_MAP, envOf, useShellMeta, LocaleClock, MentionsBadge, NotificationsBell, searchHint, SystemSwitcher, useCurrentSystem } from "@/ui/shell/global";
import { AcademyBands, LearnWelcome } from "@/ui/screens/learn/bands";
import { useV2Session } from "@/lib/v2/hooks";
import { useCounts } from "@/lib/v2/queries";
import { useUnreadMentions } from "@/lib/v2/roles-queries";
import { useTenantSettings } from "@/lib/v2/admin-queries";

// Lazy slot: the one chat instance, scoped by whichever screen is open.
const AletheiaPanel = lazy(() => import("@/ui/kit/AletheiaPanel"));

function PreferencesSync() {
  const { user } = useAuth();
  usePreferencesSync(user?.id);
  return null;
}

function ChatHost({ children }: { children: ReactNode }) {
  return <AletheiaProvider initialOpen={useSearchParams().get("aletheia") === "1"}>{children}</AletheiaProvider>;
}

function Shell({ children }: { children: ReactNode }) {
  useInterfaceLang();
  const fx = useFixture();
  const path = usePathname() ?? "";
  const { user, logout } = useAuth();
  const chat = useAletheia();
  const link = (p: string) => withFixture(p, fx);
  const router = useRouter();
  const [palette, setPalette] = useState(false);
  const screen = useRegisteredCommands();
  const [q, setQ] = useState("");
  const found = usePaletteSearch(palette ? q : "");
  const [viewAs, setViewAs] = useState(false);
  const session = useV2Session();
  const [keys, setKeys] = useState(false);
  const { current: system } = useCurrentSystem();
  const tenantName = useTenantSettings().data?.name ?? null;
  const env = envOf(system);
  const pageMeta = useShellMeta();
  const [hint, setHint] = useState("Ctrl K"); // i18n-ignore
  useEffect(() => { const id = window.setTimeout(() => setHint(searchHint()), 0); return () => window.clearTimeout(id); }, []);
  const menu = [
    { id: "profile", label: t("Profile and preferences"), onClick: () => router.push(withFixture("/me", fx)) },
    // The top-bar health word and bell hide at phone width, so the menu carries both.
    { id: "inbox", label: t("Inbox"), onClick: () => router.push(withFixture("/me/notifications", fx)) },
    { id: "status", label: t("Platform status"), onClick: () => router.push("/status") },
    ...(session.can("manage_users") && !session.viewAs && !session.shared ? [{ id: "view-as", label: t("View as a role"), onClick: () => setViewAs(true) }] : []),
    { id: "keys", label: t("Keyboard shortcuts"), onClick: () => setKeys(true) },
    ...(fx ? [] : [{ id: "out", label: t("Sign out"), onClick: logout }]),
  ];
  useEffect(() => {
    // "g" then a letter jumps to a place, as in the old interface. The chord lapses after 1.2 seconds.
    const CHORDS = CHORD_MAP;
    let armed = 0;
    const k = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette((p) => !p); return; }
      const el = e.target as HTMLElement | null;
      if (e.metaKey || e.ctrlKey || e.altKey || el?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el?.tagName ?? "")) return;
      const key = e.key.toLowerCase();
      if (armed && Date.now() - armed < 1200 && CHORDS[key]) { armed = 0; e.preventDefault(); router.push(withFixture(CHORDS[key], fx)); return; }
      if (key === "?") { e.preventDefault(); setKeys(true); return; }
      if (key === "/") { const dock = document.querySelector<HTMLInputElement>(".mx-dock-in"); if (dock) { e.preventDefault(); dock.focus(); } return; }
      armed = key === "g" ? Date.now() : 0;
    };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [router, fx]);
  // Primary tabs. Everything else is in MORE, the palette and the chords.
  const sections = [
    { id: "home", label: t("Home"), href: "/" },
    { id: "objects", label: t("Objects"), href: "/o" },
    { id: "clean", label: t("Clean"), href: PATHS.work },
    { id: "load", label: t("Load"), href: PATHS.load },
    { id: "monitor", label: t("Monitor"), href: "/monitor" },
    { id: "insights", label: t("Insights"), href: "/insights" },
    { id: "setup", label: t("Setup"), href: PATHS.more },
  ].map((s) => ({ ...s, href: link(s.href), active: s.href === "/" ? path === "/" : path.startsWith(s.href) }));
  const moreItems = [
    { id: "runs", label: t("Runs"), href: PATHS.runs },
    { id: "rules", label: t("Rules"), href: "/rules" },
    { id: "mdm", label: t("MDM"), href: "/mdm" },
    { id: "systems", label: t("Systems"), href: "/s" },
    { id: "people", label: t("People"), href: "/people" },
    { id: "governance", label: t("Governance"), href: "/governance" },
    { id: "requests", label: t("Requests"), href: "/requests" },
    { id: "workflows", label: t("Workflows"), href: "/requests/workflows" },
    // Approvals only for those who may decide; the screen itself refuses the rest.
    ...(session.can("approve") ? [{ id: "approvals", label: t("Approvals"), href: "/approvals" }] : []),
    { id: "reports", label: t("Reports"), href: "/reports" },
    { id: "learn", label: t("Learning"), href: "/learn" },
  ].map((m) => ({ ...m, href: link(m.href) }));
  const counts = useCounts().data;
  const mentions = useUnreadMentions().data?.count ?? 0;
  const on = (h: string) => (h === "/" ? path === "/" : path.startsWith(h));
  const place = (id: string, label: string, href: string, icon: string, count?: number | null) => ({ id, label, href: link(href), icon, active: on(href), count });
  // The Noon line rail: five groups, real routes only. Counts come from GET /shell/counts.
  const rail = {
    groups: [
      { id: "understand", label: t("Understand"), items: [place("home", t("Home"), "/", "home"), place("objects", t("Objects"), "/o", "cube"), place("runs", t("Runs"), PATHS.runs, "run"), place("insights", t("Insights"), "/insights", "graph")] },
      { id: "clean", label: t("Clean"), items: [place("clean", t("Clean"), PATHS.work, "cycle", counts?.fix), place("mdm", t("MDM"), "/mdm", "inbox", counts?.inbox), place("rules", t("Rules"), "/rules", "flag")] },
      { id: "move", label: t("Move"), items: [place("load", t("Load"), PATHS.load, "truck"), place("systems", t("Systems"), "/s", "flow"), place("requests", t("Requests"), "/requests", "book")] },
      { id: "assure", label: t("Assure"), items: [place("governance", t("Governance"), "/governance", "shield"), place("monitor", t("Monitor"), "/monitor", "pulse"), ...(session.can("approve") ? [place("approvals", t("Approvals"), "/approvals", "check")] : [])] },
      { id: "platform", label: t("Platform"), items: [place("people", t("People"), "/people", "users"), place("reports", t("Reports"), "/reports", "book"), place("setup", t("Setup"), PATHS.more, "gear")] },
    ],
    mentions: { label: mentions > 0 ? t("{n} unread mentions", { n: mentions }) : t("Mentions"), href: link("/me/notifications"), count: mentions },
  };
  // The phone bar: the four places a phone is for. Approve shows only for those who may decide.
  const phoneFour = [
    place("home", t("Home"), "/", "home"),
    place("findings", t("Findings"), "/work/findings", "flag", counts?.fix),
    ...(session.can("approve") ? [place("approvals", t("Approve"), "/approvals", "check")] : []),
    place("aletheia", t("Aletheia"), "/insights/aletheia", "spark"),
  ];
  const commands = [
    ...[...sections, ...moreItems].map((s) => ({ id: s.id, label: t("Go to {place}", { place: s.label }), group: t("Go to"), run: () => router.push(s.href) })),
    { id: "act-learn", label: t("Open learning"), group: t("Actions"), run: () => router.push(link("/learn")) },
    { id: "act-keys", label: t("Keyboard shortcuts"), group: t("Actions"), run: () => setKeys(true) },
    { id: "act-status", label: t("Platform status"), group: t("Actions"), run: () => router.push("/status") },
  ];
  const chords: [string, string][] = [["g h", t("Home")], ["g o", t("Objects")], ["g c", t("Clean")], ["g l", t("Load")], ["g m", t("Monitor")], ["g r", t("Runs")], ["g u", t("Rules")], ["g k", t("Insights")], ["g a", t("Admin")], [hint, t("Jump to")], ["?", t("Keyboard shortcuts")]];
  return (
    <>
    <AppShell
      brand={t("Meridian")}
      rail={rail}
      sections={sections}
      navLabel={t("Main sections")}
      skipLabel={t("Skip to content")}
      skipNavLabel={t("Skip links")}
      sourceLabel={t("Source system")}
      environment={<>{env ? <EnvBadge environment={system?.environment} title={env === "PROD" ? t("Production system") : env === "QA" ? t("Quality assurance system") : t("Development system")} /> : null}<SystemSwitcher /></>}
      prod={env === "PROD"}
      menuExtra={<><SystemSwitcher /><LocaleClock inMenu /></>}
      user={{ name: user?.name ?? user?.email ?? t("Demo user"), email: user?.email, meta: [session.label, ...(tenantName ? [tenantName] : [])] }}
      userMenuLabel={t("Account menu")}
      menu={menu}
      more={{ label: t("More"), items: moreItems }}
      tabBar={phoneTabs(sections, moreItems, t("Phone navigation"), t("More"))}
      mobileTabs={{ label: t("Phone navigation"), tabs: phoneFour, more: { label: t("More"), items: [...sections.map(({ id, label, href }) => ({ id, label, href })), ...moreItems, { id: "admin", label: t("Admin"), href: link("/admin") }].filter((m) => !phoneFour.some((x) => x.href === m.href)), active: !phoneFour.some((x) => x.active) } }}
      search={{ label: t("Jump to"), hint, onOpen: () => setPalette(true) }}
      dock={chat.open ? null : (
        <AletheiaDock
          scope={chat.scope?.label ?? t("Asking about the whole landscape")}
          placeholder={t("Ask Aletheia")}
          inputLabel={t("Ask a question")}
          send={t("Send")}
          onOpen={() => chat.setOpen(true)}
          onAsk={(q) => { chat.setOpen(true); chat.ask(q); }}
        />
      )}
      banner={<><Banners /><FailedJobLine /><AcademyBands /></>}
      actions={<><HealthWord /><MentionsBadge /><NotificationsBell /></>}
      launcher={{ label: t("Ask Aletheia"), onOpen: () => chat.setOpen(true) }}
      aside={chat.open ? (
        <Suspense fallback={null}>
          <AletheiaPanel
            labels={{ title: t("Aletheia"), scope: t("Asking about the whole landscape"), close: t("Close"), inputLabel: t("Ask a question"), send: t("Send"), evidence: t("Evidence"), suggestionsLabel: t("Suggested questions"), threadLabel: t("Conversation") }}
          />
        </Suspense>
      ) : null}
    >
      <PageMetaDefaults.Provider value={pageMeta}>{children}</PageMetaDefaults.Provider>
    </AppShell>
    <CommandPalette
      open={palette}
      onClose={() => { setPalette(false); setQ(""); }}
      commands={commands}
      context={screen.commands}
      contextLabel={screen.label}
      onQuery={setQ}
      extra={found}
      onAsk={(q) => { chat.setOpen(true); chat.ask(q); }}
      label={t("Command palette")}
      placeholder={t("Go to a screen or ask Aletheia")}
      askLabel={(q) => t("Ask Aletheia: {q}", { q })}
      emptyLabel={t("No matches")}
      askGroup={t("Ask Aletheia")}
      recentLabel={t("Recent")}
      footer={[t("Up and down to move"), t("Enter to open"), t("Escape to close")]}
    />
    <Sheet open={keys} onClose={() => setKeys(false)} label={t("Keyboard shortcuts")} closeLabel={t("Close")}>
      <dl className="mx-keys">{chords.map(([k, l]) => <div key={k}><dt><kbd>{k}</kbd></dt><dd>{l}</dd></div>)}</dl>
    </Sheet>
    {path === "/" ? <LearnWelcome /> : null}
    <ViewAsSheet open={viewAs} onClose={() => setViewAs(false)} />
    </>
  );
}

/** The shell root: tokens, theme and density applied as soon as they change, and the interface language on the root and on <html> (WCAG 3.1.1). */
function Root({ children }: { children: ReactNode }) {
  const { tag } = useInterfaceLang();
  useDocumentLang(tag);
  const { density } = useAuroraPrefs();
  return <div className="mx-root" lang={tag} data-density={density}>{children}</div>;
}

/** Same sign-in and permissions chain as the current app; fixture mode skips sign-in. */
export function Frame({ children }: { children: ReactNode }) {
  const fx = useFixture();
  const path = usePathname() ?? "";
  // The status page and share links are public: no sign-in, no navigation.
  if (path === "/status" || path.startsWith("/share/")) {
    return <Standalone><Suspense fallback={null}><ToastHost><SheetHost sheets={SHEETS} closeLabel={t("Close")}>{children}</SheetHost></ToastHost></Suspense></Standalone>;
  }
  const inner = <Suspense fallback={null}><ChatHost><ToastHost><SheetHost sheets={SHEETS} closeLabel={t("Close")}><Shell>{children}</Shell></SheetHost><StepUpHost /></ToastHost></ChatHost></Suspense>;
  if (fx) return <Root><DemoBar />{inner}</Root>;
  return (
    <AuthGuard>
      <PermissionsProvider>
        <PreferencesSync />
        <Root>{inner}</Root>
        <RequestAccessHost />
      </PermissionsProvider>
    </AuthGuard>
  );
}
