import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as sys from "@/lib/api/v2/sys";
import type { SAPSystemExtended } from "@/types/api";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { ConnectionTab } from "./ConnectionTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ecc = { id: "s1", name: "Sandbox", system_type: "ecc", host: "sap.internal", client: "100", sysnr: "00", username: "RFCUSER", base_url: null, company_id: null, auth_type: "rfc", environment: "QAS" } as unknown as SAPSystemExtended;
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ConnectionTab s={ecc} /></ToastHost></AletheiaProvider>);

describe("ConnectionTab", () => {
  it("tests the edited settings", async () => {
    const spy = vi.spyOn(sys, "testEditedConnection").mockResolvedValue({ connected: true, message: "Reached." } as Awaited<ReturnType<typeof sys.testEditedConnection>>);
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Test these settings" }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith("s1", expect.anything()));
    expect(await screen.findByText(/^Connected\./)).toBeTruthy();
  });

  it("shows the failure as not connected", async () => {
    vi.spyOn(sys, "testEditedConnection").mockRejectedValue(new Error("host down"));
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Test these settings" }));
    expect(await screen.findByText(/^Not connected\. host down/)).toBeTruthy();
  });

  it("asks for the permission when the user may not manage systems", () => {
    window.history.replaceState(null, "", "/s?fixture=1&role=viewer");
    mount();
    expect(screen.getByText("Ask a programme lead for the manage systems permission.")).toBeTruthy();
  });
});
