import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

import { briefing, Briefing, ConfigImpact } from "./InsightsD";
import type { AletheiaFinding } from "@/lib/api/v2/insights";

const f = (id: string, impact: number, affected: number) => ({ check_id: id, name: id, impact, affected }) as unknown as AletheiaFinding;

describe("briefing", () => {
  it("is null when nothing fails", () => expect(briefing([], () => "")).toBeNull());
  it("names the rule count, records and the top rule", () => {
    expect(briefing([f("A1", 1, 5), f("B2", 9, 7)], (id) => `text ${id}`)).toMatch(/2 rules fail on 12 records\. Start with B2 text B2\./);
  });
});

describe("Design D insight blocks in fixture mode", () => {
  it("Briefing leads with one fix action", async () => {
    mount(<Briefing />);
    const box = await screen.findByTestId("insights-briefing", undefined, { timeout: 5000 });
    expect(box.textContent).toContain("rules fail on");
    expect(screen.getByRole("link", { name: "Fix the failing records" })).toBeTruthy();
  });
  it("ConfigImpact shows the target system features", async () => {
    mount(<ConfigImpact />);
    expect(await screen.findByText("Target system features")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("table", { name: "Target system features" }) ?? screen.queryByText("No feature impact mapped")).toBeTruthy(), { timeout: 5000 });
  });
});
