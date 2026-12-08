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

import { MonitorPulse } from "./MonitorPulse";
import * as score from "@/lib/api/v2/score";

describe("MonitorPulse", () => {
  it("draws the 30 day score trend", async () => {
    mount(<MonitorPulse />);
    expect(await screen.findByRole("img", { name: /Composite score of each run in the last 30 days|No scored run/ }, { timeout: 5000 })).toBeTruthy();
  });

  it("says so when the history cannot be loaded", async () => {
    vi.spyOn(score, "getScoreHistory").mockRejectedValue(new Error("down"));
    mount(<MonitorPulse />);
    expect(await screen.findByText("The score history could not be loaded", undefined, { timeout: 5000 })).toBeTruthy();
  });
});
