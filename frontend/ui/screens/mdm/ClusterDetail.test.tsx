import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Match } from "./Match";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/match?fixture=1");
});
afterEach(() => undo());

describe("ClusterDetail", () => {
  it("opens from the clusters tab with members, scores against the thresholds and the suggested survivor", async () => {
    renderWithQuery(<AletheiaProvider><Match /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: /Clusters/ }));
    const open = await screen.findAllByRole("button", { name: "Cluster detail" });
    fireEvent.click(open[open.length - 1]);
    const sheet = await screen.findByRole("dialog", { name: "Cluster detail" });
    await waitFor(() => expect(within(sheet).getByRole("group", { name: "Match scores" })).toBeTruthy());
    const scores = within(sheet).getByRole("group", { name: "Match scores" });
    expect(scores.textContent).toContain("93%");
    expect(scores.textContent).toContain("Needs review");
    expect(within(sheet).getByRole("group", { name: "Cluster members" }).textContent).toContain("100871");
    expect(sheet.textContent).toContain("95%");
    await waitFor(() => expect(sheet.textContent).toMatch(/MATNR=\d+/), { timeout: 3000 });
    expect(sheet.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});
