import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { DelegationPanel, FollowingPanel, ShareLinksPanel, ShortcutsCard } from "./MePanels";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const h = vi.hoisted(() => ({
  v: "fixture" as "fixture" | "empty" | "error",
  refetch: (() => Promise.resolve()) as () => Promise<unknown>,
  empty: { watches: { watches: [] }, del: { away: [], covering: [] }, links: { links: [] } },
}));
const state = (data: unknown, real: () => unknown) =>
  h.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch: h.refetch }
    : h.v === "empty" ? { isLoading: false, isError: false, data, refetch: h.refetch } : real();
vi.mock("@/lib/v2/roles-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/roles-queries")>();
  return {
    ...m,
    useMyWatches: () => state(h.empty.watches, () => m.useMyWatches()),
    useMyDelegations: () => state(h.empty.del, () => m.useMyDelegations()),
    useShareLinks: (all: boolean) => state(h.empty.links, () => m.useShareLinks(all)),
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); h.v = "fixture"; window.history.replaceState(null, "", "/me?fixture=1"); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost>
  <FollowingPanel /><DelegationPanel /><ShareLinksPanel /><ShortcutsCard />
</ToastHost></AletheiaProvider>);

describe("MePanels", () => {
  it("renders the panels and the shortcuts card", async () => {
    mount();
    for (const title of ["Following", "Delegation", "Share links", "Shortcuts"]) {
      expect((await screen.findAllByText(title)).length).toBeGreaterThan(0);
    }
    expect((await screen.findByRole("link", { name: "Set up cover" })).getAttribute("title")).toBe("Set up cover in People");
  });

  it("shows each empty state", async () => {
    h.v = "empty";
    mount();
    for (const heading of ["You follow nothing yet", "No cover arranged", "You have shared no links"]) {
      expect(await screen.findByText(heading)).toBeTruthy();
    }
  });

  it("shows the error state and retries the read", async () => {
    h.v = "error";
    const refetch = vi.fn(() => Promise.resolve());
    h.refetch = refetch;
    mount();
    expect((await screen.findAllByText("This could not be loaded")).length).toBe(3);
    fireEvent.click(screen.getAllByRole("button", { name: "Try again" })[0]);
    expect(refetch).toHaveBeenCalled();
  });

  it("stops following an item", async () => {
    mount();
    const stop = (await screen.findAllByRole("button", { name: "Stop" }))[0];
    expect(stop.getAttribute("title")).toBe("Stop following this");
    fireEvent.click(stop);
    expect(await screen.findByText("You no longer follow this.")).toBeTruthy();
  });
});
