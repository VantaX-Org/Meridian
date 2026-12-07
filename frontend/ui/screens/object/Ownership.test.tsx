import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { Ownership } from "./Ownership";

const m = vi.hoisted(() => ({ owners: vi.fn(), defs: vi.fn(), put: vi.fn(), can: vi.fn() }));
vi.mock("@/lib/api/v2/mdm", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/mdm")>()), getObjectOwners: m.owners, putOwner: m.put }));
vi.mock("@/lib/api/v2/requests", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/requests")>()), listDefinitions: m.defs }));
vi.mock("@/lib/v2/approvals-queries", () => ({ useAssignable: () => ({ data: [{ id: "u1", name: "Thandi Mokoena" }, { id: "u2", name: "Pieter Botha" }] }) }));
vi.mock("@/lib/v2/hooks", () => ({ useV2Session: () => ({ can: m.can, shared: false, viewAs: null }) }));

const def = (assignee: Record<string, unknown>) => ({ items: [{ id: "d1", key: "fb", name: "Fix batch", object_kind: "fix_batch", active: true, definition: { steps: [{ name: "Approve", assignee }] } }] });
const row = (ref: string, owner: string | null, steward: string | null) => ({ kind: "object", ref, owner_user_id: owner ? "u1" : null, owner_name: owner, steward_user_id: steward ? "u2" : null, steward_name: steward, updated_at: null });

beforeEach(() => { m.can.mockReturnValue(false); m.put.mockResolvedValue({}); });
afterEach(() => vi.clearAllMocks());

describe("Ownership", () => {
  it("shows owner, steward and the approver from a data-owner step together, each with a role", async () => {
    m.owners.mockResolvedValue([row("material_master", "Thandi Mokoena", "Pieter Botha"), row("customer_master", "Other", null)]);
    m.defs.mockResolvedValue(def({ rule: "data_owner" }));
    renderWithQuery(<Ownership module="material_master" />);
    const table = await screen.findByRole("group", { name: "Ownership" });
    for (const role of ["Owner", "Steward", "Approver"]) expect(within(table).getByText(role)).toBeTruthy();
    expect(within(table).getAllByText("Thandi Mokoena").length).toBe(2);
    expect(within(table).getByText("Pieter Botha")).toBeTruthy();
    expect(within(table).getByText("First step of the active fix-batch workflow.")).toBeTruthy();
  });

  it("empty slots say who can assign them, and the approver falls back to the four-eyes role", async () => {
    m.owners.mockResolvedValue([]);
    m.defs.mockResolvedValue({ items: [] });
    renderWithQuery(<Ownership module="material_master" />);
    const table = await screen.findByRole("group", { name: "Ownership" });
    expect(within(table).getAllByText("Not set. Someone with the assign permission can assign one.").length).toBe(2);
    expect(within(table).getByText("Anyone holding approve")).toBeTruthy();
    expect(within(table).queryByRole("button", { name: "Assign" })).toBeNull();
  });

  it("a user with the assign permission sets the owner and keeps the steward", async () => {
    m.can.mockReturnValue(true);
    m.owners.mockResolvedValue([row("material_master", null, "Pieter Botha")]);
    m.defs.mockResolvedValue(def({ rule: "manager" }));
    renderWithQuery(<Ownership module="material_master" />);
    const table = await screen.findByRole("group", { name: "Ownership" });
    expect(within(table).getByText("Requester's manager")).toBeTruthy();
    fireEvent.change(within(table).getByLabelText("Choose the Owner"), { target: { value: "u1" } });
    fireEvent.click(within(table).getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(m.put).toHaveBeenCalledWith("object", "material_master", "u1", "u2"));
  });
});
