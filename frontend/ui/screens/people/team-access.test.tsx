import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import * as roles from "@/lib/api/v2/roles";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { TeamAccessSheet, teamChoices } from "./TeamAccess";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  resetRolesFixture();
  window.history.replaceState(null, "", "/people?fixture=1");
});
afterEach(() => { undo(); vi.restoreAllMocks(); });

describe("teamChoices", () => {
  it("limits roles per object and expands an unscoped steward to every object", () => {
    const c = teamChoices([
      { system_id: null, module: "material_master", roles: ["data_capturer"] },
      { system_id: null, module: "employee_central", roles: ["data_capturer", "data_enhancer"] },
    ], []);
    expect([...c.keys()]).toEqual(["employee_central", "material_master"]);
    expect(c.get("material_master")).toEqual(["data_capturer"]);
    expect(c.get("employee_central")).toEqual(["data_enhancer", "data_capturer"]);
    const all = teamChoices([{ system_id: null, module: null, roles: ["data_enhancer"] }], ["a", "b"]);
    expect([...all.keys()]).toEqual(["a", "b"]);
  });
});

describe("Team roles sheet", () => {
  it("groups members by object and offers only the roles the caller may hand out", async () => {
    renderWithQuery(<TeamAccessSheet />);
    const mat = await screen.findByRole("region", { name: /material master/i }, { timeout: 5000 });
    expect(within(mat).getAllByRole("listitem")).toHaveLength(2);
    expect(within(mat).getAllByText("Material master").length).toBeGreaterThan(0);
    const [, object, role] = screen.getAllByRole("combobox");
    fireEvent.change(object, { target: { value: "business_partner" } });
    await waitFor(() => expect(within(role).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["data_capturer"]));
  });

  it("removes a member", async () => {
    const spy = vi.spyOn(roles, "removeTeamGrant");
    renderWithQuery(<TeamAccessSheet />);
    const mat = await screen.findByRole("region", { name: /material master/i }, { timeout: 5000 });
    expect(within(mat).queryByRole("button", { name: "Remove" })).toBeNull();
    fireEvent.click(within(mat).getAllByRole("button", { name: "More actions" })[0]);
    fireEvent.click(within(mat).getByRole("menuitem", { name: "Remove" }));
    expect(spy).not.toHaveBeenCalled();
    const ask = await screen.findByRole("alertdialog");
    fireEvent.click(within(ask).getByRole("button", { name: "Remove from team" }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith("tg-1"));
  });
});
