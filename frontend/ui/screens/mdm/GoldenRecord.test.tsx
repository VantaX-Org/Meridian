import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import AletheiaPanel from "@/ui/kit/AletheiaPanel";
import { AletheiaProvider } from "@/ui/kit";
import { GoldenRecord } from "./GoldenRecord";

const labels = { title: "Aletheia", scope: "All objects", close: "Close", inputLabel: "Ask a question", send: "Send", evidence: "Evidence", suggestionsLabel: "Suggested questions", threadLabel: "Conversation" };
const screenWithChat = () => (
  <AletheiaProvider>
    <GoldenRecord id="gr-0" />
    <AletheiaPanel labels={labels} />
  </AletheiaProvider>
);

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/golden/gr-0?fixture=1");
});
afterEach(() => undo());

describe("GoldenRecord", () => {
  it("renders its title and real fixture content without a middle dot", async () => {
    renderWithQuery(screenWithChat());
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1), { timeout: 4000 });
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("leaves Ask Aletheia to the dock instead of the page header", async () => {
    renderWithQuery(screenWithChat());
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("button", { name: "Ask Aletheia" })).toBeNull();
  });

  it("disables the steward actions for a viewer and says why", async () => {
    window.history.replaceState(null, "", "/mdm/golden/gr-0?fixture=1&role=viewer");
    renderWithQuery(screenWithChat());
    const save = await screen.findByRole("button", { name: "Save override" }, { timeout: 4000 });
    expect((save as HTMLButtonElement).disabled).toBe(true);
    const promote = screen.queryByRole("button", { name: "Promote" });
    if (promote) expect((promote as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getAllByText("Your role cannot approve.").length).toBeGreaterThan(0);
  });

  it("keeps the steward actions open for a steward", async () => {
    window.history.replaceState(null, "", "/mdm/golden/gr-0?fixture=1&role=steward");
    renderWithQuery(screenWithChat());
    await screen.findByRole("button", { name: "Save override" }, { timeout: 4000 });
    expect(screen.queryByText("Your role cannot approve.")).toBeNull();
  });
});
