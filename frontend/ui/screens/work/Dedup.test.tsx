import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Dedup } from "./Dedup";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/work?fixture=1"); });
afterEach(() => undo());

describe("Dedup", () => {
  it("walks pair, preview, confirm, merge", async () => {
    renderWithQuery(<AletheiaProvider><Dedup /></AletheiaProvider>);
    fireEvent.click(await screen.findByText("0000100231", {}, { timeout: 5000 }));
    expect(await screen.findByText("After the merge")).toBeTruthy();
    const merge = screen.getByRole("button", { name: "Merge these records" }) as HTMLButtonElement;
    const reason = screen.getByLabelText(/Reason for your decision/) as HTMLTextAreaElement;
    expect(reason.value).toMatch(/% match/);
    fireEvent.change(reason, { target: { value: "" } });
    expect(merge.disabled).toBe(true);
    fireEvent.change(reason, { target: { value: "Same company" } });
    expect(merge.disabled).toBe(false);
    fireEvent.click(merge);
    expect(await screen.findByText(/1 record is merged away/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Merge" }));
    expect(await screen.findByText(/is folded into it/)).toBeTruthy();
    // The loser's open issues close and its pending fixes pass to the survivor.
    expect(screen.getByTestId("merge-handover").textContent).toMatch(/3 open issues of .+ closed; 1 fixes carried/);
  });
});

describe("Dedup on one record", () => {
  it("lists only the pairs holding the record and compares them side by side", async () => {
    renderWithQuery(<AletheiaProvider><Dedup objectType="material_master" recordKey="MATNR=000000000010004711" /></AletheiaProvider>);
    expect(await screen.findByText("Duplicates of this record")).toBeTruthy();
    fireEvent.click(await screen.findByText("000000000010006640", {}, { timeout: 5000 }));
    expect(await screen.findByText("After the merge")).toBeTruthy();
    expect(screen.getAllByText("Seal kit, hydraulic pump").length).toBeGreaterThan(0);
    expect(screen.queryByText("0000100231")).toBeNull();
  });
});

describe("Dedup not a duplicate", () => {
  // Runs last: the fixture remembers decided pairs, and the merge test above takes dd-1.
  it("keeps both records with the suggested reason", async () => {
    renderWithQuery(<AletheiaProvider><Dedup /></AletheiaProvider>);
    fireEvent.click(await screen.findByText("000000000010004711", {}, { timeout: 5000 }));
    expect(await screen.findByText("After the merge")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Not a duplicate" }));
    expect(await screen.findByText(/Later runs will not propose this pair again/)).toBeTruthy();
    const dialogButtons = screen.getAllByRole("button", { name: "Not a duplicate" });
    fireEvent.click(dialogButtons[dialogButtons.length - 1]);
    expect(await screen.findByText(/Kept apart/)).toBeTruthy();
  });
});
