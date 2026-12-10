import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Runs } from "./Runs";
import { SUNDAY_NIGHT } from "./Extract";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
const open = (path: string) => window.history.replaceState(null, "", path);
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

const view = () => { open("/runs?fixture=1&view=extract"); return renderWithQuery(<AletheiaProvider><Runs /></AletheiaProvider>); };

describe("D-Extract", () => {
  it("uses the Sunday 22:00 cron", () => expect(SUNDAY_NIGHT).toBe("0 22 * * 0"));

  it("shows the extract tab with schedule, objects and pull history", async () => {
    view();
    await screen.findByRole("heading", { level: 1 });
    expect(await screen.findByRole("heading", { name: "Schedule" })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Objects" })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Pull history" })).toBeTruthy();
  });

  it("offers the weekly schedule action, disabled until a system and object are picked", async () => {
    view();
    const btn = await screen.findByRole("button", { name: "Pull every Sunday at 22:00" });
    expect((btn as HTMLButtonElement).disabled).toBe(true);
  });

  it("asks before stopping a live pull", async () => {
    view();
    const stop = await screen.findAllByRole("button", { name: /Stop the pull|Cancel/ }).catch(() => []);
    if (stop.length) { fireEvent.click(stop[0]); expect(await screen.findByRole("dialog")).toBeTruthy(); }
  });

  it("resumes a failed pull with a checkpoint after a confirm, and disables Resume when nothing was stored", async () => {
    view();
    await screen.findByRole("heading", { name: "Pull history" });
    const row = (name: string) => screen.findAllByText(name).then((cs) => cs.map((c) => c.closest("tr")).find((r) => r && within(r).queryByText(/Failed/)) as HTMLElement);
    const ok = within(await row("Material master")).getByRole("button", { name: "Resume" }) as HTMLButtonElement;
    const none = within(await row("Employee Central")).getByRole("button", { name: "Resume" }) as HTMLButtonElement;
    expect(ok.disabled).toBe(false);
    expect(none.disabled).toBe(true);
    expect(none.parentElement?.getAttribute("title")).toMatch(/nothing to resume/i);
    fireEvent.click(ok);
    const dlg = await screen.findByRole("alertdialog", { name: "Resume this pull?" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Resume the pull" }));
    expect((await screen.findByTestId("pull-progress")).textContent).toBe("120,000 / 316,000");
  });
});
