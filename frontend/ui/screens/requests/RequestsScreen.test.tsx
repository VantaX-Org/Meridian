import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { push } from "@/ui/testing/nav-store";
import { AletheiaProvider } from "@/ui/kit";
import { resetRequestsFixture } from "@/lib/api/v2/fixtures/requests";
import { RequestsScreen } from "./RequestsScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "real" as "real" | "empty" | "fail" | "slow", calls: 0, views: [] as string[] }));
vi.mock("@/lib/api/v2/requests", async (orig) => {
  const real = await orig<typeof import("@/lib/api/v2/requests")>();
  return {
    ...real,
    listRequests: vi.fn(async (p: Parameters<typeof real.listRequests>[0]) => {
      s.calls += 1;
      s.views.push(String(p?.view));
      if (s.mode === "slow") return new Promise(() => undefined);
      if (s.mode === "fail") throw new Error("boom");
      if (s.mode === "empty") return { items: [] };
      return real.listRequests(p);
    }),
  };
});

let undo: () => void = () => undefined;
const wrap = () => renderWithQuery(<AletheiaProvider><RequestsScreen /></AletheiaProvider>);
beforeEach(() => {
  undo = stubLayout();
  resetRequestsFixture();
  s.calls = 0;
  s.views = [];
  push.mockClear();
  window.history.replaceState(null, "", "/requests?fixture=1");
});
afterEach(() => undo());

describe("RequestsScreen", () => {
  it("lists requests with the summary tiles and opens one on click", async () => {
    s.mode = "real";
    wrap();
    const row = (await screen.findAllByRole("row", {}, { timeout: 4000 }))[1];
    expect(screen.getByLabelText("Request summary")).toBeTruthy();
    fireEvent.click(row);
    await waitFor(() => expect(push).toHaveBeenCalledWith(expect.stringMatching(/^\/requests\/CR-/)));
  });

  it("switches view when a chip is chosen", async () => {
    s.mode = "real";
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: "All requests" }));
    await waitFor(() => expect(s.views).toContain("all"));
  });

  it("says when no requests are in the view", async () => {
    s.mode = "empty";
    wrap();
    expect(await screen.findByText("No requests here")).toBeTruthy();
  });

  it("shows loading, and an error whose retry reads again", async () => {
    s.mode = "slow";
    const { unmount } = wrap();
    expect(screen.getByLabelText("Loading")).toBeTruthy();
    unmount();
    s.mode = "fail";
    wrap();
    expect(await screen.findByText("This could not be loaded")).toBeTruthy();
    const before = s.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
  });
});
