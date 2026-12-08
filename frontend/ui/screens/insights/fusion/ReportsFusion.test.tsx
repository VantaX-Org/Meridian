import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

import { ReportsFusion } from "./ReportsFusion";

describe("ReportsFusion", () => {
  it("renders the library with the build-your-own card", async () => {
    mount(<ReportsFusion />);
    expect(await screen.findByText("Build your own", undefined, { timeout: 8000 })).toBeTruthy();
    expect(await screen.findByText("Schedules")).toBeTruthy();
  });
  it("New schedule button has a title", async () => {
    mount(<ReportsFusion />);
    const b = await screen.findByRole("button", { name: "New schedule" }, { timeout: 8000 });
    expect(b.getAttribute("title")).toBe("Add a report schedule");
  });
  it("Queue buttons carry a title explaining themselves", async () => {
    mount(<ReportsFusion />);
    const x = await screen.findByRole("button", { name: "Queue Excel" }, { timeout: 8000 });
    expect(x.getAttribute("title")).toBe("Queue the export as an Excel file");
  });
});
