import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as sys from "@/lib/api/v2/sys";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { InterfacesTab } from "./InterfacesTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><InterfacesTab id={ID} /></ToastHost></AletheiaProvider>);

describe("InterfacesTab", () => {
  it("shows the loading state, then the policy, the last run's calls and the register", async () => {
    mount();
    expect(screen.getByLabelText("Loading")).toBeTruthy();
    expect(await screen.findByText("In force: Any interface")).toBeTruthy();
    expect(screen.getByText("SAP calls of the last run")).toBeTruthy();
    expect(screen.getByText(/1,290 calls, 0 refused, 1 errors/)).toBeTruthy();
    expect(screen.getByText(/SAP\/abap-atc-cr-cv-s4hc at f5ca759 \(Apache-2.0\)/)).toBeTruthy();
  });

  it("says when no run has recorded SAP calls yet", async () => {
    const real = await sys.getSystemInterfaces(ID);
    vi.spyOn(sys, "getSystemInterfaces").mockResolvedValue({ ...real, runs: [] });
    mount();
    expect(await screen.findByText("No SAP calls recorded yet")).toBeTruthy();
  });

  it("shows the error state with a retry when the read fails", async () => {
    const get = vi.spyOn(sys, "getSystemInterfaces").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("Could not load this")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  });

  it("saves a policy for the system and shows it in force", async () => {
    const put = vi.spyOn(sys, "updateSystem");
    mount();
    fireEvent.change(await screen.findByLabelText("Policy for this system"), { target: { value: "released" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith(ID, { interface_policy: "released" }));
    expect(await screen.findByText("In force: Released APIs only")).toBeTruthy();
    expect(screen.getByText("Set on this system.")).toBeTruthy();
  });
});
