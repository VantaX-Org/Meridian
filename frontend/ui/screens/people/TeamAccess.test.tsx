import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import * as roles from "@/lib/api/v2/roles";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { TeamAccessSheet } from "./TeamAccess";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetRolesFixture(); window.history.replaceState(null, "", "/people?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<ToastHost><TeamAccessSheet /></ToastHost>);

describe("TeamAccessSheet", () => {
  it("adds the picked person to the team", async () => {
    const add = vi.spyOn(roles, "addTeamGrant");
    mount();
    const btn = await screen.findByRole("button", { name: "Add to team" }, { timeout: 5000 });
    fireEvent.click(btn);
    await waitFor(() => expect(add).toHaveBeenCalledTimes(1));
    expect(add.mock.calls[0][0].module).toBeTruthy();
  });

  it("says when there is nothing to staff and nobody on the team", async () => {
    vi.spyOn(roles, "getTeamOptions").mockResolvedValue({ scopes: [], people: [] } as unknown as roles.TeamOptions);
    vi.spyOn(roles, "getTeam").mockResolvedValue([]);
    mount();
    expect(await screen.findByText("No objects to staff")).toBeTruthy();
    expect(await screen.findByText("Nobody on your team yet")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(roles, "getTeam").mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});
