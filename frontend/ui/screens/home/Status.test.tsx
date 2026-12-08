import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Status } from "./Status";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/status?fixture=1"); });
afterEach(() => undo());

describe("Status", () => {
  it("shows the overall state, components and server errors", async () => {
    renderWithQuery(<Status />);
    expect(await screen.findByRole("heading", { level: 1, name: "Status" })).toBeTruthy();
    expect(screen.getByText("Overall")).toBeTruthy();
    expect(screen.getAllByText("Components").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Server errors, last 24 hours").length).toBeGreaterThan(0);
  });
});
