import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import type { AuditEntry } from "@/lib/api/audit";
import { policyBlocks } from "@/lib/api/v2/step10";
import { PacksView } from "./rules/RulesViews";
import { PolicyBlocked } from "./requests/RequestScreen";
import { AuditChange } from "./admin/ops/Audit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/rules?fixture=1"); });
afterEach(() => undo());

describe("policy submit gates", () => {
  it("shows each class with its gate and saves a new one", async () => {
    renderWithQuery(<ToastHost><PacksView /></ToastHost>);
    const vendor = (await screen.findByLabelText("Submit gate for Vendor bank data")) as HTMLSelectElement;
    expect(vendor.value).toBe("critical");
    const shelf = screen.getByLabelText("Submit gate for Shelf life and expiry") as HTMLSelectElement;
    expect(shelf.value).toBe("");
    fireEvent.change(shelf, { target: { value: "medium" } });
    expect(await screen.findByText("Submit gate saved")).toBeTruthy();
    await waitFor(() => expect((screen.getByLabelText("Submit gate for Shelf life and expiry") as HTMLSelectElement).value).toBe("medium"));
  });

  it("a class of a pack that is not applied cannot gate", async () => {
    renderWithQuery(<ToastHost><PacksView /></ToastHost>);
    const identity = (await screen.findByLabelText("Submit gate for Identity of natural persons")) as HTMLSelectElement;
    expect(identity.disabled).toBe(true);
  });
});

describe("a request blocked by policy", () => {
  const blocks = policyBlocks({ response: { data: { detail: { detail: "Blocked by policy: x", policy_blocks: [
    { pack_id: "gxp", class_id: "shelf_life", label: "Shelf life and expiry", authority: "21 CFR 211.137", min_severity: "medium",
      fields: ["MARA.MHDHB"], rules: [{ check_id: "MM326", severity: "medium", field: "MARA.IPRKZ", message: "not a value of its SAP domain" }] },
  ] } } } });

  it("reads the blocks from the refusal and names the class, authority and failing rule", () => {
    expect(blocks).toHaveLength(1);
    expect(policyBlocks(new Error("x"))).toEqual([]);
    render(<PolicyBlocked blocks={blocks} />);
    expect(screen.getByText("Blocked by policy")).toBeTruthy();
    expect(screen.getByText("Shelf life and expiry")).toBeTruthy();
    expect(screen.getByText("21 CFR 211.137")).toBeTruthy();
    expect(screen.getByText("MM326")).toBeTruthy();
    expect(screen.getByText("not a value of its SAP domain")).toBeTruthy();
  });
});

describe("audit change detail", () => {
  const entry: AuditEntry = {
    id: "a1", actor_user_id: "u1", actor_email: "steward@example.com", action: "policy_gate_set", entity_type: "policy_class",
    entity_id: "gxp:shelf_life", method: "PUT", path: "/policy-packs/gxp/classes/shelf_life/gate", status_code: 200, ip: null,
    user_agent: null, before_json: null, after_json: { min_severity: "medium" }, created_at: "2026-12-06T08:00:00Z",
  };

  it("shows who, what, before and after", () => {
    const onClose = vi.fn();
    render(<AuditChange entry={entry} onClose={onClose} />);
    expect(screen.getByText(/steward@example.com/)).toBeTruthy();
    expect(screen.getByText("gxp:shelf_life")).toBeTruthy();
    expect(screen.getByText("No value recorded")).toBeTruthy();
    expect(screen.getByText(/min_severity/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });
});
