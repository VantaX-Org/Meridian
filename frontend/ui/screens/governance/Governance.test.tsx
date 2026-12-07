import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Governance } from "./Governance";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/governance?fixture=1"); });
afterEach(() => undo());

describe("governance hub", () => {
  it("reads live counts and links every governance and workflow screen", async () => {
    renderWithQuery(<AletheiaProvider><Governance /></AletheiaProvider>);
    expect(screen.getByRole("heading", { name: "Governance" })).toBeTruthy();
    await waitFor(() => expect(screen.queryAllByText("Loading")).toHaveLength(0));
    expect(screen.queryAllByText("Not available")).toHaveLength(0);
    expect(screen.getByText("Intact")).toBeTruthy();
    for (const path of ["/approvals", "/requests/workflows", "/work/queues", "/work/requests", "/people/contracts", "/admin/audit", "/admin/triage"]) {
      const link = document.querySelector(`a[href^="${path}"]`);
      expect(link, path).toBeTruthy();
    }
  });
});
