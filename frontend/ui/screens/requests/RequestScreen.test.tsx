import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetRequestsFixture } from "@/lib/api/v2/fixtures/requests";
import { RequestScreen } from "./RequestScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "real" as "real" | "empty" | "fail", calls: 0, comment: vi.fn(async () => ({})), cancel: vi.fn(async () => ({})) }));
vi.mock("@/lib/api/v2/requests", async (orig) => {
  const real = await orig<typeof import("@/lib/api/v2/requests")>();
  return {
    ...real,
    getRequest: vi.fn(async (...a: Parameters<typeof real.getRequest>) => {
      s.calls += 1;
      if (s.mode === "fail") throw new Error("boom");
      const r = await real.getRequest(...a);
      return s.mode === "empty" ? { ...r, comments: [], attachments: [] } : r;
    }),
    commentRequest: (...a: unknown[]) => s.comment(...(a as [])),
    cancelRequest: (...a: unknown[]) => s.cancel(...(a as [])),
  };
});

let undo: () => void = () => undefined;
const wrap = () => renderWithQuery(<AletheiaProvider><ToastHost><RequestScreen id="CR-1001" /></ToastHost></AletheiaProvider>);
beforeEach(() => {
  undo = stubLayout();
  resetRequestsFixture();
  s.calls = 0;
  s.comment.mockClear();
  s.cancel.mockClear();
  window.history.replaceState(null, "", "/requests/CR-1001?fixture=1");
});
afterEach(() => undo());

describe("RequestScreen", () => {
  it("shows the request and cancels it through Confirm", async () => {
    s.mode = "real";
    wrap();
    expect((await screen.findAllByText("New spare part: hydraulic seal kit", {}, { timeout: 4000 })).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Cancel request" }));
    fireEvent.click(screen.getByRole("alertdialog").querySelector('[data-variant="primary"]') as HTMLElement);
    await waitFor(() => expect(s.cancel).toHaveBeenCalledWith("CR-1001"));
  });

  it("keeps Post comment disabled with a reason until text is typed, then posts", async () => {
    s.mode = "empty";
    wrap();
    fireEvent.click(await screen.findByRole("tab", { name: /Comments/ }, { timeout: 4000 }));
    expect(screen.getByText("No comments yet")).toBeTruthy();
    const post = screen.getByRole("button", { name: "Post comment" });
    expect(post.hasAttribute("disabled")).toBe(true);
    expect(post.getAttribute("title")).toBe("Type a comment first.");
    fireEvent.change(screen.getByLabelText("Add a comment"), { target: { value: "Checked by Demo Approver" } });
    fireEvent.click(post);
    await waitFor(() => expect(s.comment).toHaveBeenCalledWith("CR-1001", "Checked by Demo Approver"));
  });

  it("shows an error whose retry reads again", async () => {
    s.mode = "fail";
    wrap();
    expect(await screen.findByText("This could not be loaded")).toBeTruthy();
    const before = s.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
  });
});
