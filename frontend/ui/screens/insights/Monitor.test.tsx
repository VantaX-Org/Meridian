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

import { Monitor } from "./Monitor";

describe("Monitor", () => {
  it("changes set shows Monitor and a review action with a title", async () => {
    mount(<Monitor />);
    expect(await screen.findByRole("heading", { level: 1, name: "Monitor" })).toBeTruthy();
    const btn = await screen.findByTitle("Open the alerts and the breaks behind them", undefined, { timeout: 8000 });
    expect(btn.textContent).toMatch(/Review/);
  });
  it("controls set shows Controls", async () => {
    mount(<Monitor set="controls" />);
    expect(await screen.findByRole("heading", { level: 1, name: "Controls" })).toBeTruthy();
  });
  it("Check stays disabled with a reason until a field is filled", async () => {
    window.history.replaceState(null, "", "/insights/monitor?fixture=1&view=gate");
    mount(<Monitor set="controls" />);
    const btn = (await screen.findAllByRole("button", { name: "Check" }, { timeout: 8000 }))[0] as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.getAttribute("title")).toBe("Fill in at least one field first.");
  });
});
