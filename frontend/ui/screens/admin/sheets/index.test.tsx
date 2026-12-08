import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { ADMIN_SHEETS } from "./index";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const h = vi.hoisted(() => ({ v: "ok" as "ok" | "empty" | "error", calls: 0 }));
vi.mock("@/lib/v2/help", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/help")>();
  return {
    ...m,
    loadHelp: () => {
      h.calls += 1;
      return h.v === "error" ? Promise.reject(new Error("down")) : Promise.resolve({ chapters: h.v === "empty" ? [] : [{ id: "demo", title: "Demo chapter", summary: "Demo summary", sections: [] }] });
    },
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); h.v = "ok"; h.calls = 0; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const sheet = (id: string) => renderWithQuery(<AletheiaProvider><ToastHost>{ADMIN_SHEETS[id].render(undefined)}</ToastHost></AletheiaProvider>);

describe("ADMIN_SHEETS", () => {
  it("registers every admin sheet with a label", () => {
    expect(Object.keys(ADMIN_SHEETS).sort()).toEqual(["help", "licence", "notify", "preferences", "report", "update"]);
    expect(ADMIN_SHEETS.report.label).toBe("Report guide");
  });

  it("shows the licence and version sheets", async () => {
    sheet("licence");
    expect((await screen.findAllByText("Licensed modules")).length).toBeGreaterThan(0);
    sheet("update");
    expect(await screen.findByText("Updates are run by your Meridian operator, not from this screen.")).toBeTruthy();
    sheet("report");
    expect(screen.getByText(/^Build makes a file now/)).toBeTruthy();
  });

  it("shows help chapters, and nothing when there are none", async () => {
    sheet("help");
    expect(await screen.findByText("Demo chapter")).toBeTruthy();
    h.v = "empty";
    const { container } = sheet("help");
    await waitFor(() => expect(container.querySelector("[aria-busy='true']")).toBeNull());
    expect(container.textContent).not.toContain("Help could not be loaded");
  });

  it("shows the help error and retries", async () => {
    h.v = "error";
    sheet("help");
    expect(await screen.findByText("Help could not be loaded")).toBeTruthy();
    const before = h.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(h.calls).toBeGreaterThan(before));
  });
});
