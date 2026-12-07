import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { StewardshipHub } from "./StewardshipHub";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const denied = vi.hoisted(() => ({ on: false }));
vi.mock("@/lib/api/v2/stewardship", async (orig) => {
  const mod = await orig<typeof import("@/lib/api/v2/stewardship")>();
  return { ...mod, getStewardMetrics: (...a: Parameters<typeof mod.getStewardMetrics>) => (denied.on ? Promise.reject({ response: { status: 403 } }) : mod.getStewardMetrics(...a)) };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); denied.on = false; window.sessionStorage.clear(); });
afterEach(() => undo());

const mount = () => {
  window.history.replaceState(null, "", "/approvals?view=stewardship&fixture=1");
  renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close"><StewardshipHub /></SheetHost></AletheiaProvider>);
};

describe("StewardshipHub", () => {
  it("renders the inbox with the primary approve button and switches tabs", async () => {
    mount();
    expect(await screen.findByRole("heading", { level: 1 }, { timeout: 5000 })).toBeTruthy();
    const approve = await screen.findByRole("button", { name: /^Approve \d+ selected$/ }, { timeout: 5000 });
    expect(approve.getAttribute("title")).toBeTruthy();
    expect((approve as HTMLButtonElement).disabled).toBe(true);
    expect(document.body.textContent ?? "").not.toMatch(/\bu-(an|tm|pk|me)\b/);
    fireEvent.click(screen.getByRole("tab", { name: "Metrics" }));
    expect(await screen.findByText("Open full metrics", {}, { timeout: 5000 })).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("shows the denied state on 403", async () => {
    denied.on = true;
    mount();
    expect(await screen.findByText("You do not have access to this", {}, { timeout: 5000 })).toBeTruthy();
  });
});
