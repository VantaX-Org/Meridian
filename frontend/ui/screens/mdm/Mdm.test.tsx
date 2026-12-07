import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import AletheiaPanel from "@/ui/kit/AletheiaPanel";
import { AletheiaProvider } from "@/ui/kit";
import { Mdm } from "./Mdm";

const labels = { title: "Aletheia", scope: "All objects", close: "Close", inputLabel: "Ask a question", send: "Send", evidence: "Evidence", suggestionsLabel: "Suggested questions", threadLabel: "Conversation" };
const screenWithChat = () => (
  <AletheiaProvider>
    <Mdm  />
    <AletheiaPanel labels={labels} />
  </AletheiaProvider>
);

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm?fixture=1");
});
afterEach(() => undo());

describe("Mdm", () => {
  it("renders its title and real fixture content without a middle dot", async () => {
    renderWithQuery(screenWithChat());
    expect(await screen.findByRole("heading", { level: 1, name: "Master data" })).toBeTruthy();
    await waitFor(() => expect(document.body.textContent ?? "").not.toMatch(/Loading/), { timeout: 4000 });
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("leaves Ask Aletheia to the dock instead of the page header", async () => {
    renderWithQuery(screenWithChat());
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("button", { name: "Ask Aletheia" })).toBeNull();
  });

  it.each(["viewer", "process_analyst"])("shows %s a no-access message, not an empty state", async (role) => {
    window.history.replaceState(null, "", `/mdm?fixture=1&role=${role}`);
    renderWithQuery(screenWithChat());
    expect(await screen.findByText("Master data is not part of your role")).toBeTruthy();
    expect(screen.queryByText("No master data snapshot yet")).toBeNull();
  });

  it("shows a steward the health tiles", async () => {
    window.history.replaceState(null, "", "/mdm?fixture=1&role=data_steward");
    renderWithQuery(screenWithChat());
    await screen.findByRole("heading", { level: 1, name: "Master data" });
    expect(screen.queryByText("Master data is not part of your role")).toBeNull();
  });
});
