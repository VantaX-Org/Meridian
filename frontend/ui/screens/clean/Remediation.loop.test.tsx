import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Remediation } from "./Remediation";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
// The batch list still reads through the v1 client, which has no fixture adapter; serve it from the v2 fixture.
vi.mock("@/lib/api/remediation", async (orig) => {
  const mod = await orig<typeof import("@/lib/api/remediation")>();
  const wf = await import("@/lib/api/v2/fixtures/work-fixture");
  return { ...mod, listBatches: async () => wf.batchesFixture() as unknown as Awaited<ReturnType<typeof mod.listBatches>> };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

const mount = () => {
  window.history.replaceState(null, "", "/work/proposals?fixture=1");
  renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close"><Remediation /></SheetHost></AletheiaProvider>);
};

describe("Remediation cleaning loop", () => {
  it("shows the suggested threshold and a per-object threshold input on the Modes tab", async () => {
    mount();
    fireEvent.click(await screen.findByRole("tab", { name: /^Modes/ }, { timeout: 5000 }));
    expect((await screen.findByTestId("threshold-suggestion", {}, { timeout: 5000 })).textContent).toMatch(/90 out of 100, from 405 of 412/);
    const inputs = await screen.findAllByLabelText(/^Auto-accept threshold for /, {}, { timeout: 5000 });
    expect(inputs.length).toBeGreaterThan(0);
    fireEvent.change(inputs[0], { target: { value: "40" } });
    const saves = screen.getAllByRole("button", { name: "Save" }) as HTMLButtonElement[];
    expect(saves.every((b) => b.disabled)).toBe(true);
    fireEvent.change(inputs[0], { target: { value: "95" } });
    expect((screen.getAllByRole("button", { name: "Save" }) as HTMLButtonElement[]).some((b) => !b.disabled)).toBe(true);
  });

  it("lists linked fixes for other extensions and duplicates, and re-scores a batch provisionally", async () => {
    mount();
    fireEvent.click(await screen.findByRole("tab", { name: /^Batches/ }, { timeout: 5000 }));
    const also = await screen.findAllByRole("button", { name: "Also applies" }, { timeout: 5000 });
    fireEvent.click(also[0]);
    expect(await screen.findByText("Also applies to 2 extensions / 1 duplicates", {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText("Confirmed duplicate")).toBeTruthy();
    const rescore = (screen.getAllByRole("button", { name: "Re-score" }) as HTMLButtonElement[]).find((b) => !b.disabled);
    expect(rescore).toBeTruthy();
    fireEvent.click(rescore as HTMLButtonElement);
    const card = await screen.findByTestId("rescore", {}, { timeout: 5000 });
    await waitFor(() => expect(card.textContent).toMatch(/73\.2/));
    expect(card.textContent).toMatch(/14 resolved, 2 still failing, 2 rules run/);
    expect(screen.getByText("Provisional until next extract")).toBeTruthy();
  });
});
