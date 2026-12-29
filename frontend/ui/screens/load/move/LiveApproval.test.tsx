import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderScreen } from "../test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { liveBlock } from "@/lib/api/next/move";
import { LiveApprovalCard } from "./LiveApproval";
import { APPROVAL, route } from "./move-fixture";

const who = vi.hoisted(() => ({ id: "u-other", may: true }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useCurrentUser: () => ({ id: who.id }) }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<typeof import("@/lib/permissions")>()), useCan: () => () => who.may }));
vi.mock("@/lib/api/client", async (orig) => {
  const m = await orig<typeof import("@/lib/api/client")>();
  const mk = () => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() });
  return { ...m, default: mk(), uploadApiClient: mk() };
});

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  who.id = "u-other";
  who.may = true;
  window.history.replaceState(null, "", "/load/move");
});
afterEach(() => undo());

const B = "/api/v1/migration/move";
const GET = `GET ${B}/plans/p1/live-approval`;
const POST = `POST ${B}/plans/p1/live-approval`;

describe("LiveApprovalCard", () => {
  it("lets a second user approve, and a rejection needs a comment", async () => {
    const calls = route({ [GET]: APPROVAL, [POST]: {} });
    renderScreen(<LiveApprovalCard planId="p1" />);
    const reject = (await screen.findByRole("button", { name: "Reject live load" })) as HTMLButtonElement;
    expect(reject.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Comment"), { target: { value: "Wrong plant" } });
    expect(reject.disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Approve live load" }));
    await waitFor(() => expect(calls.find((c) => c.key === POST)?.body).toEqual({ decision: "approved", comment: "Wrong plant" }));
  });

  it("tells the preparer a different user must decide", async () => {
    who.id = "u-prep";
    route({ [GET]: APPROVAL });
    renderScreen(<LiveApprovalCard planId="p1" />);
    expect(await screen.findByText(/You prepared this plan/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve live load" })).toBeNull();
  });

  it("explains who must approve when the role cannot", async () => {
    who.may = false;
    route({ [GET]: APPROVAL });
    renderScreen(<LiveApprovalCard planId="p1" />);
    expect(await screen.findByText("Your role cannot approve.")).toBeTruthy();
    expect(screen.getByText(/Ask a user who can approve, other than Priya Nair/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve live load" })).toBeNull();
  });

  it("shows who decided and when, and the reject comment", async () => {
    route({ [GET]: { ...APPROVAL, decision: "rejected", decided_by: "u-x", decided_by_label: "Sam Okoye", decided_at: "2026-12-01T09:00:00Z", comment: "Wrong plant" } });
    renderScreen(<LiveApprovalCard planId="p1" />);
    expect(await screen.findByText("Wrong plant")).toBeTruthy();
    expect(screen.getByText(/Sam Okoye/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve live load" })).toBeNull();
  });
});

describe("liveBlock", () => {
  it("opens only for an approval by someone other than the user", () => {
    const ok = { ...APPROVAL, decision: "approved" as const, decided_by: "u-other" };
    expect(liveBlock(undefined, "me")).toBeTruthy();
    expect(liveBlock(APPROVAL, "me")).toMatch(/second user must approve/);
    expect(liveBlock({ ...APPROVAL, decision: "rejected" }, "me")).toMatch(/rejected/);
    expect(liveBlock(ok, "u-other")).toMatch(/different user must start/);
    expect(liveBlock(ok, "me")).toBeNull();
  });
});
