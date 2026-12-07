import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { CleanCycle } from "./CleanCycle";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const denied = vi.hoisted(() => ({ on: false }));
vi.mock("@/lib/v2/queries", async (orig) => {
  const mod = await orig<typeof import("@/lib/v2/queries")>();
  return { ...mod, useLandscape: (...a: Parameters<typeof mod.useLandscape>) => {
    const r = mod.useLandscape(...a);
    return denied.on ? ({ ...r, data: undefined, error: { response: { status: 403 } } } as unknown as typeof r) : r;
  } };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); denied.on = false; window.sessionStorage.clear(); });
afterEach(() => undo());

const mount = () => {
  window.history.replaceState(null, "", "/work/clean/material-master?fixture=1");
  renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close"><CleanCycle object="material-master" /></SheetHost></AletheiaProvider>);
};

describe("CleanCycle", () => {
  it("renders the cycle with the primary upload button and no middle dot", async () => {
    mount();
    const up = await screen.findByRole("button", { name: "Upload cleaned workbook" }, { timeout: 5000 });
    expect(up.getAttribute("title")).toBeTruthy();
    expect(await screen.findByText("Score climb", {}, { timeout: 5000 })).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("shows the denied state on 403", async () => {
    denied.on = true;
    mount();
    expect(await screen.findByText("You do not have access to this", {}, { timeout: 5000 })).toBeTruthy();
  });
});
