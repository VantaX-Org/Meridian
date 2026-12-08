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

import { render } from "@testing-library/react";
import { ForecastChart } from "./ForecastChart";

describe("ForecastChart", () => {
  it("names the latest reading and lists the legend with the forecast range", () => {
    render(<ForecastChart label="Score trend" target={85} data={[
      { axis: "R1", value: 70 }, { axis: "R2", value: 74, point: 74, low: 72, high: 76 }, { axis: "R3", point: 78, low: 74, high: 82 },
    ]} />);
    expect(screen.getByRole("img", { name: /Score trend\. Latest 74\.0, with 3 points shown/ })).toBeTruthy();
    expect(screen.getByRole("list", { name: "Legend" }).textContent).toContain("Forecast range");
  });

  it("leaves the range out of the legend without bounds", () => {
    render(<ForecastChart label="Score trend" data={[{ axis: "R1", value: 70 }]} />);
    expect(screen.getByRole("list", { name: "Legend" }).textContent).not.toContain("Forecast range");
  });
});
