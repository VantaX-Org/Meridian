import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { MonitorBoard } from "./MonitorBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/monitor?fixture=1"); });
afterEach(() => undo());

describe("monitor board in fixture mode", () => {
  it("shows the tiles, the learned monitors with their actions and the quiet breaks", async () => {
    renderWithQuery(<AletheiaProvider><MonitorBoard /></AletheiaProvider>);
    expect(await screen.findByTestId("monitor-board", undefined, { timeout: 5000 })).toBeTruthy();
    expect((await screen.findAllByText("Monitors breaking", undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
    expect((await screen.findAllByText("MARA.BRGEW", undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Field emptied").length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Acknowledge" }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("link", { name: "Open" }).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(await screen.findByRole("menuitem", { name: "Acknowledge all low" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Clean what broke" })).toBeTruthy();
    expect(screen.getByText("Quiet breaks")).toBeTruthy();
    expect(screen.getByText("MM021")).toBeTruthy();
  });

  it("filters the monitor table by the severity cell that is pressed", async () => {
    renderWithQuery(<AletheiaProvider><MonitorBoard /></AletheiaProvider>);
    const all = await screen.findByRole("button", { name: "Monitors breaking" }, { timeout: 5000 });
    // no cobalt tint on the first tile: it is not pressed unless a filter is on
    expect(all.getAttribute("aria-pressed")).not.toBe("true");
    expect(screen.getByRole("columnheader", { name: /Usual range/ })).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: /Last breach/ })).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: /Baseline runs/ })).toBeTruthy();
    // the breach time carries its zone, so two readers in two places read the same moment
    const times = Array.from(document.querySelectorAll(".mx-num")).map((n) => n.textContent ?? "").filter((x) => /\d{1,2}:\d{2}/.test(x));
    expect(times.length).toBeGreaterThan(0);
    expect(times.every((x) => /(UTC|GMT|[A-Z]{2,5}[+-]?\d*)$/.test(x.trim()))).toBe(true);
    const cells = Array.from(document.querySelectorAll(".mx-kpis .mx-kpi")).slice(1, 5);
    const empty = cells.find((c) => c.querySelector(".mx-kpi-v")?.textContent === "0");
    const full = cells.find((c) => c.querySelector(".mx-kpi-v")?.textContent !== "0");
    if (full) {
      const btn = full.querySelector("button") as HTMLButtonElement;
      fireEvent.click(btn);
      await waitFor(() => expect(btn.getAttribute("aria-pressed")).toBe("true"));
      expect(screen.getByRole("group", { name: "Learned monitors" }).textContent).toContain(btn.textContent ?? "");
    }
    if (empty) {
      fireEvent.click(empty.querySelector("button") as HTMLButtonElement);
      expect(await screen.findByText("No breaks")).toBeTruthy();
    }
  });
});
