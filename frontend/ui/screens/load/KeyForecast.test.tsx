import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { KeyForecast } from "./KeyForecast";
import { run, scenario } from "./keyTestData";

const m = vi.hoisted(() => ({ get: vi.fn(), run: vi.fn(), validate: vi.fn(), agree: vi.fn(), runGet: vi.fn(), rules: vi.fn(), ovr: vi.fn(), coll: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/key-forecast", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/key-forecast")>()),
  getScenario: m.get, runForecast: m.run, validateScenario: m.validate, agreeScenario: m.agree, getForecastRun: m.runGet, getMappingRules: m.rules, getOverrides: m.ovr, getCollisions: m.coll,
}));

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/keys/ks-1?fixture=1");
  m.get.mockResolvedValue(scenario());
  m.runGet.mockResolvedValue(run());
  m.rules.mockResolvedValue({ items: [] });
  m.ovr.mockResolvedValue({ items: [], next: null });
  m.coll.mockResolvedValue({ items: [], next: null });
  m.run.mockResolvedValue({ run_id: "kr-2", job_id: "j" });
  m.validate.mockResolvedValue({ ok: false, violations: [{ code: "group_without_confirmed_rule", count: 2, examples: ["material:ROH"] }] });
  m.agree.mockResolvedValue(scenario({ status: "agreed" }));
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><KeyForecast id="ks-1" /></SheetHost></ToastHost></AletheiaProvider>);

describe("KeyForecast", () => {
  it("loads, then shows the five tabs and the header actions", async () => {
    m.get.mockReturnValueOnce(new Promise(() => undefined));
    const a = mount();
    expect(screen.getByRole("status", { name: "Loading the forecast" })).toBeTruthy();
    a.unmount();
    mount();
    expect(await screen.findByRole("heading", { name: "Plant merge wave 1" })).toBeTruthy();
    for (const n of ["Summary", "Collisions", "Number ranges", "Mapping", "Segments"]) expect(screen.getByRole("tab", { name: n })).toBeTruthy();
    for (const n of ["Run forecast", "Check mapping", "Agree", "Download mapping"]) expect(screen.getByRole("button", { name: n })).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.get.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Plant merge wave 1" })).toBeTruthy();
  });

  it("hides the segments tab for a business partner only scenario", async () => {
    m.get.mockResolvedValue(scenario({ objects: ["business_partner"] }));
    mount();
    await screen.findByRole("heading", { name: "Plant merge wave 1" });
    expect(screen.queryByRole("tab", { name: "Segments" })).toBeNull();
  });

  it("shows a run that has not happened as Not forecast yet, with the action", async () => {
    m.get.mockResolvedValue(scenario({ status: "draft", latest_run: null }));
    mount();
    expect(await screen.findByText("Not forecast yet")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Run forecast" })[1]);
    await waitFor(() => expect(m.run).toHaveBeenCalledWith("ks-1"));
  });

  it("shows a failed run with its error text and Run again", async () => {
    m.get.mockResolvedValue(scenario({ latest_run: run({ status: "failed", error: "No stored data on the target" }) }));
    mount();
    expect(await screen.findByText("The forecast failed")).toBeTruthy();
    expect(screen.getByText("No stored data on the target")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run again" }));
    await waitFor(() => expect(m.run).toHaveBeenCalled());
  });

  it("shows the job line while a run is working", async () => {
    m.get.mockResolvedValue(scenario({ latest_run: run({ status: "running" }) }));
    mount();
    expect(await screen.findByText("Working")).toBeTruthy();
    expect((screen.getAllByRole("button", { name: "Run forecast" })[0] as HTMLButtonElement).disabled).toBe(true);
  });

  it("keeps Agree disabled with the first violation as its tip until the mapping is safe", async () => {
    mount();
    await screen.findByRole("heading", { name: "Plant merge wave 1" });
    const agree = screen.getByRole("button", { name: "Agree" }) as HTMLButtonElement;
    expect(agree.disabled).toBe(true);
    expect(agree.title).toBe("Check the mapping first.");
    fireEvent.click(screen.getByRole("button", { name: "Check mapping" }));
    expect(await screen.findByText("2 groups have no confirmed rule")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Agree" }) as HTMLButtonElement).title).toBe("2 groups have no confirmed rule");
  });

  it("agrees once the check passes and says the mapping is complete and safe", async () => {
    m.validate.mockResolvedValue({ ok: true, violations: [] });
    mount();
    await screen.findByRole("heading", { name: "Plant merge wave 1" });
    fireEvent.click(screen.getByRole("button", { name: "Check mapping" }));
    expect(await screen.findByText("The mapping is complete and safe")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Agree" }));
    await waitFor(() => expect(m.agree).toHaveBeenCalledWith("ks-1"));
  });
});
