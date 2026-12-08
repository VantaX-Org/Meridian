import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as roles from "@/lib/api/v2/roles";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { resetStep9Fixture } from "@/lib/api/v2/fixtures/step9";
import { Contracts } from "./Contracts";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/people?fixture=1"); resetRolesFixture(); resetStep9Fixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Contracts /></ToastHost></AletheiaProvider>);

describe("Contracts", () => {
  it("lists contracts and creates a new one", async () => {
    const first = (await roles.listContracts()).contracts[0];
    const make = vi.spyOn(roles, "createContract");
    mount();
    expect(await screen.findByText(first.name)).toBeTruthy();
    expect(screen.getByText("Select a contract")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "New contract" }));
    fireEvent.change(screen.getByLabelText(/^Name/, { selector: "input" }), { target: { value: "Demo supply contract" } });
    fireEvent.change(screen.getByLabelText(/^Producer/, { selector: "input" }), { target: { value: "Demo Steward" } });
    fireEvent.change(screen.getByLabelText(/^Consumer/, { selector: "input" }), { target: { value: "Demo Approver" } });
    fireEvent.click(screen.getByRole("button", { name: "Create contract" }));
    await waitFor(() => expect(make).toHaveBeenCalledWith(expect.objectContaining({ name: "Demo supply contract", producer: "Demo Steward", consumer: "Demo Approver" })));
  });

  it("says when there are no contracts", async () => {
    vi.spyOn(roles, "listContracts").mockResolvedValue({ contracts: [] } as unknown as Awaited<ReturnType<typeof roles.listContracts>>);
    mount();
    expect(await screen.findByText("No contracts")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(roles, "listContracts").mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});
