import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import type { WorkGroup } from "@/lib/api/v2/work";
import { orderRules, RuleRail } from "./RuleRail";

const m = vi.hoisted(() => ({ getGroups: vi.fn() }));
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work")>()), getGroups: m.getGroups }));

beforeEach(() => { window.history.replaceState(null, "", "/work"); });
afterEach(() => vi.clearAllMocks());

const g = (check_id: string, severity: string, records: number) =>
  ({ check_id, severity, records, population: 1000, message: `Message ${check_id}`, field: "MEINS", proposed: 2 }) as unknown as WorkGroup;
const groups = [g("MM010", "low", 900), g("MM142", "critical", 40), g("MM020", "critical", 400)];

describe("RuleRail", () => {
  it("orders capping rules first, then by failing records", () => {
    expect(orderRules(groups).map((x) => x.check_id)).toEqual(["MM020", "MM142", "MM010"]);
  });

  it("lists the rules and picks one, then clears it", async () => {
    m.getGroups.mockResolvedValue({ version_id: "v1", built: true, total: 3, groups });
    const onPick = vi.fn();
    const { unmount } = renderWithQuery(<RuleRail module="material_master" picked={null} onPick={onPick} decided={new Map([["MM142", 5]])} />);
    expect(await screen.findByText("Message MM142")).toBeTruthy();
    expect(screen.getByText("5 decided")).toBeTruthy();
    fireEvent.click(screen.getByText("Message MM142"));
    expect(onPick).toHaveBeenCalledWith("MM142");
    unmount();
    renderWithQuery(<RuleRail module="material_master" picked="MM142" onPick={onPick} decided={new Map()} />);
    fireEvent.click(await screen.findByText("Message MM142"));
    expect(onPick).toHaveBeenLastCalledWith(null);
  });

  it("says no rule has open work", async () => {
    m.getGroups.mockResolvedValue({ version_id: "v1", built: true, total: 0, groups: [] });
    renderWithQuery(<RuleRail module="material_master" picked={null} onPick={() => undefined} decided={new Map()} />);
    expect(await screen.findByText("No rule has open work.")).toBeTruthy();
  });

  it("retries after an error", async () => {
    m.getGroups.mockRejectedValue(new Error("down"));
    renderWithQuery(<RuleRail module="material_master" picked={null} onPick={() => undefined} decided={new Map()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(m.getGroups).toHaveBeenCalledTimes(2));
  });
});
