import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as stewardship from "@/lib/api/v2/stewardship";
import { Stewardship } from "./Stewardship";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/people/stewardship?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Stewardship /></ToastHost></AletheiaProvider>);

describe("Stewardship", () => {
  it("shows the backlog strip and the breakdown cards", async () => {
    mount();
    expect(await screen.findByText("Backlog")).toBeTruthy();
    expect(screen.getByText("SLA compliance")).toBeTruthy();
    expect(screen.getByText("By steward")).toBeTruthy();
  });

  it("says when there is no steward breakdown", async () => {
    const m = await stewardship.getStewardMetrics();
    vi.spyOn(stewardship, "getStewardMetrics").mockResolvedValue({ ...m, items_by_status: {}, items_by_type: {}, steward_breakdown: [] });
    mount();
    expect(await screen.findByText("No steward breakdown")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(stewardship, "getStewardMetrics").mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click((await screen.findAllByRole("button", { name: "Try again" }))[0]);
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});
