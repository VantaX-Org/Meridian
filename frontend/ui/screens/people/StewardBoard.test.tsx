import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { resetStewardQueueFixture } from "@/lib/api/v2/fixtures/steward-queue";
import { StewardBoard } from "./StewardBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); resetStewardQueueFixture(); window.history.replaceState(null, "", "/people/stewardship?fixture=1"); });
afterEach(() => undo());

describe("StewardBoard", () => {
  it("shows held fixes, then allocates the unowned ones only after a confirm with the count", async () => {
    renderWithQuery(<AletheiaProvider><StewardBoard /></AletheiaProvider>);
    expect(await screen.findByRole("group", { name: "My held fixes" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Allocate" }));
    await screen.findByRole("group", { name: "Fixes without an owner" });
    fireEvent.change(await screen.findByLabelText("Give them to"), { target: { value: "u-me" } });
    fireEvent.click(await screen.findByRole("button", { name: /^Allocate \d+ fixes$/ }));
    expect(await screen.findByText(/^Allocate \d+ fixes\?$/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Allocate" }));
    await waitFor(() => expect(screen.getByText("Everything has an owner")).toBeTruthy());
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("says why each fix is held in words, with the engine's basis beneath", async () => {
    renderWithQuery(<AletheiaProvider><StewardBoard /></AletheiaProvider>);
    await screen.findByRole("group", { name: "My held fixes" });
    expect((await screen.findAllByText("Manual mode: waits for a steward")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Below the auto-apply bar").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Seen on 41 of 43 sibling materials").length).toBeGreaterThan(0);
    expect(screen.getAllByText("MM-BUOM-001").length).toBeGreaterThan(0);
  });

  it("undoes an auto batch from the engine's own batch list after a confirm", async () => {
    renderWithQuery(<AletheiaProvider><StewardBoard /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: "Undo auto" }));
    await screen.findByRole("group", { name: "Auto batches" });
    expect(screen.getByText("Weekly base unit sweep")).toBeTruthy();
    expect(screen.getByText("14")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo this batch" }));
    expect(await screen.findByText("Undo 14 fixes?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo batch" }));
    await waitFor(() => expect(screen.getByText("Nothing to undo")).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Undo this batch" })).toBeNull();
  });

  it("sets one rule to Auto while its object stays Manual, and says the rule now sets its own mode", async () => {
    renderWithQuery(<AletheiaProvider><StewardBoard /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: "Rule modes" }));
    await screen.findByRole("group", { name: "Cleaning mode by rule" });
    const group = screen.getAllByRole("radiogroup", { name: "Cleaning mode for MM-BUOM-001" })[0];
    fireEvent.click(within(group).getByRole("radio", { name: "Auto" }));
    fireEvent.click(await screen.findByRole("button", { name: "Switch to Auto" }));
    await waitFor(() => expect(within(screen.getAllByRole("radiogroup", { name: "Cleaning mode for MM-BUOM-001" })[0]).getByRole("radio", { name: "Auto" }).getAttribute("aria-checked")).toBe("true"));
    expect(screen.getAllByText("This rule").length).toBeGreaterThan(0);
    expect(within(screen.getByRole("radiogroup", { name: "Cleaning mode for Material master" })).getByRole("radio", { name: "Manual" }).getAttribute("aria-checked")).toBe("true");
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});
