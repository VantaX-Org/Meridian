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

import { MdmSeriesCard, QueueCards } from "./MonitorSeries";

describe("MonitorSeries", () => {
  it("QueueCards shows bottlenecks and steward capacity", async () => {
    mount(<QueueCards />);
    expect(await screen.findByText("Queue bottlenecks")).toBeTruthy();
    expect(screen.getByText("Steward capacity")).toBeTruthy();
    expect(await screen.findByText("Stewards needed", undefined, { timeout: 5000 })).toBeTruthy();
  });
  it("MdmSeriesCard offers a window picker", async () => {
    mount(<MdmSeriesCard />);
    expect((await screen.findAllByRole("combobox", undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
  });
});
