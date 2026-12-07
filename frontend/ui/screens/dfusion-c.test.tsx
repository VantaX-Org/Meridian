import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Queues } from "./work/Queues";
import { LoadD } from "./load/LoadD";
import { MonitorD, useMonitorHeadline } from "./insights/MonitorD";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());
const wrap = (el: React.ReactElement) => <AletheiaProvider>{el}</AletheiaProvider>;

function MonitorHarness() {
  const md = useMonitorHeadline();
  return <MonitorD scope="monitor" mon={md.mon} weeks={md.weeks} />;
}

describe("Direction D screens, group C", () => {
  it("Queues shows a sentence headline, the Aletheia card and a working queue table", async () => {
    window.history.replaceState(null, "", "/work/queues?fixture=1");
    renderWithQuery(wrap(<Queues />));
    await waitFor(() => expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/You hold \d+/), { timeout: 4000 });
    expect(document.querySelector(".mx-dask")).not.toBeNull();
  });

  it("Load shows the load order card and the Aletheia card", async () => {
    window.history.replaceState(null, "", "/load?fixture=1");
    renderWithQuery(wrap(<LoadD scope="load" />));
    await waitFor(() => expect(document.querySelector(".mx-dask")).not.toBeNull(), { timeout: 4000 });
    expect(screen.getByText("Load order")).toBeTruthy();
  });

  it("Monitor shows back-after-clean and alerts cards", async () => {
    window.history.replaceState(null, "", "/monitor?fixture=1");
    renderWithQuery(wrap(<MonitorHarness />));
    await waitFor(() => expect(screen.getByText("Back after clean")).toBeTruthy(), { timeout: 4000 });
    expect(screen.getByText("Alerts")).toBeTruthy();
  });
});
