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

import { MonitorD, useMonitorHeadline } from "./MonitorD";

function Probe() {
  const h = useMonitorHeadline();
  return <><p data-testid="head">{h.headline}</p><MonitorD scope="monitor" mon={h.mon} weeks={h.weeks} /></>;
}

describe("MonitorD", () => {
  it("writes the headline sentence and shows both cards", async () => {
    mount(<Probe />);
    await waitFor(() => expect(screen.getByTestId("head").textContent).toMatch(/open alerts\. .* cleaned records came back/), { timeout: 5000 });
    expect(screen.getByText("Back after clean")).toBeTruthy();
    expect(screen.getByText("Alerts")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the records" }).getAttribute("title")).toBe("Open the records that came back");
  });
});
