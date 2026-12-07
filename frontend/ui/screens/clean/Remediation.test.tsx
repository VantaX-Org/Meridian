import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Remediation } from "./Remediation";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const denied = vi.hoisted(() => ({ on: false }));
vi.mock("@/lib/api/v2/cleaning", async (orig) => {
  const mod = await orig<typeof import("@/lib/api/v2/cleaning")>();
  return { ...mod, getProposals: (...a: Parameters<typeof mod.getProposals>) => (denied.on ? Promise.reject({ response: { status: 403 } }) : mod.getProposals(...a)) };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); denied.on = false; window.sessionStorage.clear(); });
afterEach(() => undo());

const mount = () => {
  window.history.replaceState(null, "", "/work/proposals?fixture=1");
  renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close"><Remediation /></SheetHost></AletheiaProvider>);
};

describe("Remediation", () => {
  it("renders the fix proposals with one primary accept button and no middle dot", async () => {
    mount();
    expect(await screen.findByRole("heading", { level: 1 }, { timeout: 5000 })).toBeTruthy();
    const accept = await screen.findByRole("button", { name: /^Accept suggestion for \d+$/ }, { timeout: 5000 });
    expect(accept.getAttribute("title")).toBeTruthy();
    expect(screen.getByRole("tab", { name: /^Proposals/ })).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("shows the denied state on 403", async () => {
    denied.on = true;
    mount();
    expect(await screen.findByText("You do not have access to this", {}, { timeout: 5000 })).toBeTruthy();
  });
});
