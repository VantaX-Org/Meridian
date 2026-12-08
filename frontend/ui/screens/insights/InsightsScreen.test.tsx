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

import { InsightsScreen } from "./InsightsScreen";

describe("InsightsScreen", () => {
  it("findings set shows title and the Insights nav", async () => {
    mount(<InsightsScreen />);
    expect(await screen.findByRole("heading", { level: 1, name: "Insights" })).toBeTruthy();
  });
  it("money set shows Cost and owners and the cost summary", async () => {
    mount(<InsightsScreen set="money" />);
    expect(await screen.findByRole("heading", { level: 1, name: "Cost and owners" })).toBeTruthy();
    expect((await screen.findAllByRole("tab")).length).toBeGreaterThan(1);
  });
  it("rule links lead to the work queue", async () => {
    mount(<InsightsScreen set="money" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Cleansing/ }));
    const links = await screen.findAllByTestId("rule-fix-link", undefined, { timeout: 8000 });
    expect(links[0].getAttribute("href")).toMatch(/\/work\?seg=proposed&rule=/);
    expect(links[0].getAttribute("title")).toBe("Fix the records this rule fails");
  });
});
