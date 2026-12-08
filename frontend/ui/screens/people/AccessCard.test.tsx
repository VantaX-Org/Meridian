import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import * as admin from "@/lib/api/v2/admin";
import { AccessCard } from "./AccessCard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/people?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

describe("AccessCard", () => {
  it("shows the licence tiles and the admin links", async () => {
    renderWithQuery(<AccessCard />);
    expect(await screen.findByText("Licence valid to")).toBeTruthy();
    expect(screen.getByText("Seats used")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Manage users and grants" }).getAttribute("href")).toContain("/admin/users");
  });

  it("is hidden from people who cannot manage users", () => {
    window.history.replaceState(null, "", "/people?fixture=1&role=viewer");
    const { container } = renderWithQuery(<AccessCard />);
    expect(container.textContent).toBe("");
  });

  it("says when no modules are licensed", async () => {
    const lic = await admin.getLicence();
    vi.spyOn(admin, "getLicence").mockResolvedValue({ ...lic, enabled_modules: [] });
    renderWithQuery(<AccessCard />);
    expect(await screen.findByText("No modules are licensed")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(admin, "getLicence").mockRejectedValue(new Error("down"));
    renderWithQuery(<AccessCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});
