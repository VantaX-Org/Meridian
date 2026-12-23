import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { TemplateSheet } from "./TemplateSheet";

const m = vi.hoisted(() => ({ prev: vi.fn(), save: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/normalisation", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/normalisation")>()), previewTemplate: m.prev, saveTemplate: m.save }));

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/?fixture=1");
  m.prev.mockResolvedValue({ conforming: 1, total_sampled: 2, items: [
    { record_key: "M1", before: "bolt steel m8", after: "BOLT M8 STEEL", status: "ok", dropped: [], unknown: [] },
    { record_key: "M2", before: "mystery", after: null, status: "no_noun", dropped: ["the"], unknown: ["zzz"] },
  ] });
  m.save.mockResolvedValue({});
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><TemplateSheet /></SheetHost></ToastHost></AletheiaProvider>);

describe("TemplateSheet", () => {
  it("starts with a default part, a 40 character limit and a preview in words", async () => {
    mount();
    expect((screen.getByLabelText(/Longest description/) as HTMLInputElement).value).toBe("40");
    expect(await screen.findByText("BOLT M8 STEEL")).toBeTruthy();
    expect(screen.getByText("1 of 2 already follow this standard")).toBeTruthy();
    expect(screen.getAllByText("No noun found").length).toBeGreaterThan(0);
  });
  it("shows an error state for the preview with Try again", async () => {
    m.prev.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("BOLT M8 STEEL")).toBeTruthy();
  });
  it("says no material to preview when the sample is empty", async () => {
    m.prev.mockResolvedValue({ items: [], conforming: 0, total_sampled: 0 });
    mount();
    expect(await screen.findByText("No material to preview")).toBeTruthy();
  });
  it("adds, reorders and removes parts", async () => {
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Add a part" }));
    expect(screen.getByLabelText("Source of part 2")).toBeTruthy();
    expect(screen.getByLabelText("Source of part 3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Move part 3 up" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove part 3" }));
    expect(screen.queryByLabelText("Source of part 3")).toBeNull();
  });
  it("validates the length and saves a draft", async () => {
    mount();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Std A" } });
    fireEvent.change(screen.getByLabelText(/Longest description/), { target: { value: "99" } });
    expect(await screen.findByText("Between 1 and 40.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Longest description/), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Save as a draft" }));
    await waitFor(() => expect(m.save).toHaveBeenCalled());
    expect(m.save.mock.calls[0][0].name).toBe("Std A");
    expect(m.save.mock.calls[0][0].body.max_len).toBe(30);
  });
});
