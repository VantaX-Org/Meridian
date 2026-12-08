import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import * as roles from "@/lib/api/v2/roles";
import { Share } from "./Share";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const link = { id: "l1", route: "/m/material", state: {}, role: "viewer" as const, label: "Material scores", expires_at: "2026-12-31T00:00:00Z", shared_by: "Demo Steward" };

describe("Share", () => {
  it("shows the shared page with who shared it and a link to open it", async () => {
    vi.spyOn(roles, "resolveShareLink").mockResolvedValue(link);
    renderWithQuery(<Share token="tok" />);
    expect(await screen.findByText("Material scores")).toBeTruthy();
    expect(screen.getByText(/Shared by Demo Steward/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the shared page" }).getAttribute("href")).toBe("/m/material");
  });

  it("says the link is not valid when there is no token", async () => {
    vi.spyOn(roles, "resolveShareLink").mockRejectedValue(new Error("x"));
    renderWithQuery(<Share token="" />);
    expect(await screen.findByText("This link is not valid")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(roles, "resolveShareLink").mockRejectedValue(new Error("gone"));
    renderWithQuery(<Share token="tok" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
  });
});
