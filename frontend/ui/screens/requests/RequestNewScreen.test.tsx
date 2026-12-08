import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { push } from "@/ui/testing/nav-store";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetRequestsFixture } from "@/lib/api/v2/fixtures/requests";
import { roleReason } from "@/lib/permissions";
import { RequestNewScreen } from "./RequestNewScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "real" as "real" | "empty" | "fail", calls: 0, can: true, submitted: [] as string[] }));
vi.mock("@/lib/api/v2/requests", async (orig) => {
  const real = await orig<typeof import("@/lib/api/v2/requests")>();
  return {
    ...real,
    getRequestForm: vi.fn(async (...a: Parameters<typeof real.getRequestForm>) => {
      s.calls += 1;
      if (s.mode === "fail") throw new Error("boom");
      const r = await real.getRequestForm(...a);
      return s.mode === "empty" ? { ...r, fields: [] } : r;
    }),
    createRequest: vi.fn(async () => ({ id: "CR-9001" })),
    updateRequest: vi.fn(async () => ({ id: "CR-9001" })),
    submitRequest: vi.fn(async (id: string) => { s.submitted.push(id); return {}; }),
  };
});
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<object>()), useCan: () => () => s.can }));

let undo: () => void = () => undefined;
const wrap = () => renderWithQuery(<AletheiaProvider><ToastHost><RequestNewScreen /></ToastHost></AletheiaProvider>);
beforeEach(() => {
  undo = stubLayout();
  resetRequestsFixture();
  s.calls = 0;
  s.can = true;
  s.submitted = [];
  push.mockClear();
  window.history.replaceState(null, "", "/requests/new?fixture=1");
});
afterEach(() => undo());

describe("RequestNewScreen", () => {
  it("shows the form, saves a draft and submits it", async () => {
    s.mode = "real";
    wrap();
    expect(await screen.findByText("Key field", {}, { timeout: 4000 })).toBeTruthy();
    expect(screen.queryByText("No fields for this object")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByText(/Draft saved CR-9001/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(s.submitted).toEqual(["CR-9001"]));
    await waitFor(() => expect(push).toHaveBeenCalledWith(expect.stringMatching(/^\/requests\/CR-9001/)));
  });

  it("disables the actions for a role that cannot write, and says why", async () => {
    s.mode = "real";
    s.can = false;
    wrap();
    const submit = await screen.findByRole("button", { name: "Submit" });
    expect(submit.hasAttribute("disabled")).toBe(true);
    expect(submit.getAttribute("title")).toBe(roleReason("mdm.write"));
  });

  it("says when the object has no fields", async () => {
    s.mode = "empty";
    wrap();
    expect(await screen.findByText("No fields for this object")).toBeTruthy();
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
