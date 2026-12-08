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

import { InsightsFusion, nextStep, topShare } from "./InsightsFusion";

const f = (kind: string) => ({ check_id: "MM142", module: "material_master", action: { kind } }) as never;

describe("InsightsFusion helpers", () => {
  it("routes each finding kind to its next step", () => {
    expect(nextStep(f("cleanse")).to).toContain("/work?module=material_master&rule=MM142");
    expect(nextStep(f("tune")).to).toBe("/r/MM142?tab=fix");
    expect(nextStep(f("merge")).to).toBe("/mdm/match");
    expect(nextStep(f("assign")).label).toBe("Send to steward");
    expect(nextStep(f("other")).label).toBe("Open rule");
  });
  it("topShare handles empty and partial", () => {
    expect(topShare([0])).toBeNull();
    expect(topShare([10, 10], 1)).toEqual({ n: 1, pct: 50 });
  });
});

describe("InsightsFusion", () => {
  it("renders findings, export link and a disabled Ask without text", async () => {
    mount(<InsightsFusion />);
    expect((await screen.findAllByText("Findings and causes", undefined, { timeout: 8000 })).length).toBeGreaterThan(0);
    expect(await screen.findByTitle("Open the report library to export these findings")).toBeTruthy();
    const ask = (await screen.findByRole("button", { name: "Ask" })) as HTMLButtonElement;
    expect(ask.disabled).toBe(true);
  });
});
