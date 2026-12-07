import { t } from "@/lib/v2/i18n";

/** The journey map content: which screens a person walks through, in order. Every href is a real route. Titles are keys for t(). */
export interface JourneyStop { id: string; title: string; note: string; href: string; steps?: string }
export interface Journey { id: string; title: string; who: string; from: string; stops: JourneyStop[] }

export const cycleSteps = (): string[] => [t("Pull"), t("Export to Excel"), t("Fix"), t("Import"), t("Score"), t("Load")];

export const journeys = (): Journey[] => [
  { id: "start", title: t("Start"), who: t("A new person, or a new customer"), from: t("An invite mail, or the sign-in page"), stops: [
    { id: "signin", title: t("Sign in"), note: t("Password or company sign-on"), href: "/sign-in" },
    { id: "firstrun", title: t("First run"), note: t("Connect, choose objects, first pull"), href: "/s/new", steps: t("Step 1") },
    { id: "systems", title: t("Systems"), note: t("Each SAP system and its health"), href: "/s" },
    { id: "runs", title: t("Extract runs"), note: t("Watch a pull, retry, schedule"), href: "/runs", steps: t("Step 1") },
    { id: "home", title: t("Home"), note: t("The cycle board with every object"), href: "/" },
  ] },
  { id: "clean", title: t("Clean"), who: t("A steward or analyst, every week"), from: t("Home, or the Monday digest mail"), stops: [
    { id: "objects", title: t("All objects"), note: t("Every object against the gates"), href: "/o" },
    { id: "detail", title: t("Object detail"), note: t("Score, countries, runs, Aletheia"), href: "/o", steps: t("Step 5") },
    { id: "fix", title: t("Fix flow"), note: t("Workbook, fixes, new run"), href: "/o", steps: t("Steps 2 to 5") },
    { id: "queues", title: t("Steward queues"), note: t("Held items, Manual or Auto mode"), href: "/work/triage", steps: t("Step 3") },
    { id: "findings", title: t("Findings"), note: t("Worklist, search, saved views"), href: "/work/findings", steps: t("Step 3") },
    { id: "match", title: t("Match and merge"), note: t("Duplicate clusters, pair compare"), href: "/mdm/match", steps: t("Step 3") },
  ] },
  { id: "load", title: t("Load"), who: t("A migration lead, when an object passes 85"), from: t("A \"ready for load\" card on Home"), stops: [
    { id: "paired", title: t("Paired run"), note: t("Source, projected and actual score"), href: "/o" },
    { id: "load", title: t("Load"), note: t("Order, load files, approvals, reconciliation"), href: "/load", steps: t("Step 6") },
    { id: "monitor", title: t("Monitor"), note: t("What came back after cleaning"), href: "/monitor" },
  ] },
  { id: "understand", title: t("Understand"), who: t("A manager or sponsor"), from: t("The Insights section, or a monitor alert"), stops: [
    { id: "insights", title: t("Insights"), note: t("Findings, causes, cost, config impact"), href: "/insights" },
    { id: "analytics", title: t("Analytics"), note: t("Trends, forecast, slices, throughput"), href: "/work/analytics" },
    { id: "reports", title: t("Reports"), note: t("Library, schedules, executive pack"), href: "/reports" },
  ] },
  { id: "govern", title: t("Govern"), who: t("An administrator"), from: t("The Setup section"), stops: [
    { id: "rules", title: t("Rules"), note: t("Catalogue, builder, learned rules"), href: "/rules" },
    { id: "process", title: t("Process designer"), note: t("As-is flows, variants, versions"), href: "/mdm/processes" },
    { id: "scoring", title: t("Scoring and gates"), note: t("Weights, country gates, cost, stewards"), href: "/setup" },
    { id: "people", title: t("People and licence"), note: t("Access, roles, seats, licence"), href: "/people" },
    { id: "help", title: t("Help"), note: t("Videos, guides, service status"), href: "/help" },
  ] },
  { id: "patterns", title: t("Patterns"), who: t("Shared by every screen"), from: t("Any screen"), stops: [
    { id: "states", title: t("States"), note: t("Empty, loading, error, blocked"), href: "/kit" },
    { id: "mobile", title: t("Mobile width"), note: t("Phone layout rules and four screens"), href: "/kit" },
    { id: "logo", title: t("Logo and favicon"), note: t("The mark, 16 pixels to large"), href: "/kit" },
  ] },
];

export const boardCount = (js: Journey[]): number => js.reduce((n, j) => n + j.stops.length, 0);
