import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as stewardship from "@/lib/api/v2/stewardship";
import { StewardQueue } from "./StewardQueue";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/people/stewardship?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><StewardQueue /></ToastHost></AletheiaProvider>);
const item = { id: "s1", item_type: "match_review", domain: "material", status: "open", priority: "high", source_title: "Demo pump housing", assigned_to: null, ai_recommendation: "approve", ai_confidence: 0.95, due_at: null } as unknown as stewardship.StewardItem;

describe("StewardQueue", () => {
  it("lists items and approves the confident ones together", async () => {
    vi.spyOn(stewardship, "listStewardQueue").mockResolvedValue({ items: [item], total: 1 } as unknown as stewardship.StewardList);
    const bulk = vi.spyOn(stewardship, "bulkApproveSteward").mockResolvedValue({ approved: 1 } as Awaited<ReturnType<typeof stewardship.bulkApproveSteward>>);
    mount();
    expect(await screen.findByText("Demo pump housing")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve 1 confident items" }));
    await waitFor(() => expect(bulk).toHaveBeenCalledWith(["s1"]));
  });

  it("says when nothing waits", async () => {
    vi.spyOn(stewardship, "listStewardQueue").mockResolvedValue({ items: [], total: 0 } as unknown as stewardship.StewardList);
    mount();
    expect(await screen.findByText("No items")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(stewardship, "listStewardQueue").mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});
