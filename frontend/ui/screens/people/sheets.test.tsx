import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import * as roles from "@/lib/api/v2/roles";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { BalanceSheet, DelegationsSheet } from "./sheets";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetRolesFixture(); window.history.replaceState(null, "", "/people?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const wrap = (n: React.ReactNode) => renderWithQuery(<ToastHost>{n}</ToastHost>);

describe("DelegationsSheet", () => {
  it("adds a delegation for the chosen dates", async () => {
    const add = vi.spyOn(roles, "createDelegation");
    wrap(<DelegationsSheet />);
    const btn = await screen.findByRole("button", { name: "Add delegation" });
    expect((btn as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-12-20" } });
    fireEvent.change(screen.getByLabelText("Until"), { target: { value: "2026-12-31" } });
    fireEvent.click(btn);
    await waitFor(() => expect(add).toHaveBeenCalledTimes(1));
    expect(add.mock.calls[0][0]).toMatchObject({ starts_on: "2026-12-20", ends_on: "2026-12-31" });
  });

  it("says when there are no delegations", async () => {
    vi.spyOn(roles, "getMyDelegations").mockResolvedValue({ away: [], covering: [] });
    wrap(<DelegationsSheet />);
    expect(await screen.findByText("No delegations")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(roles, "getMyDelegations").mockRejectedValue(new Error("down"));
    wrap(<DelegationsSheet />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});

describe("BalanceSheet", () => {
  it("says when the load is already balanced", async () => {
    const plan = vi.spyOn(roles, "planBalance").mockResolvedValue({ moves: [], moved: 0, people: [] } as unknown as roles.BalancePlan);
    wrap(<BalanceSheet />);
    fireEvent.click(screen.getByRole("button", { name: "Plan the moves" }));
    expect(await screen.findByText("Already balanced")).toBeTruthy();
    expect(plan).toHaveBeenCalledWith("owner");
  });
});
