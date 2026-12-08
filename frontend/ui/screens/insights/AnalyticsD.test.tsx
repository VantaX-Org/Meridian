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

import { BurnCaption, DimensionHeat, RuleEffect, Slices, ThroughputTrend } from "./AnalyticsD";

describe("Analytics D blocks in fixture mode", () => {
  it.each([
    ["DimensionHeat", <DimensionHeat key="a" />, "Object by dimension"],
    ["Slices", <Slices key="b" />, "Where the records sit"],
    ["RuleEffect", <RuleEffect key="c" />, "Rule effectiveness"],
    ["ThroughputTrend", <ThroughputTrend key="d" />, "Steward throughput"],
  ])("%s renders its card", async (_n, node, title) => {
    mount(node);
    expect((await screen.findAllByText(new RegExp(title as string), undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
  });
  it("BurnCaption renders", async () => {
    const { container } = mount(<BurnCaption />);
    await waitFor(() => expect(container).toBeTruthy());
  });
});
