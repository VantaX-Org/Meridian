import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as sys from "@/lib/api/v2/sys";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { ConnectForm } from "./ConnectForm";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s/new?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ConnectForm onConnected={() => undefined} /></ToastHost></AletheiaProvider>);
const fill = () => {
  const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(new RegExp(`^${label}`)), { target: { value } });
  type("System name", "Demo ECC");
  type("Host", "sap.example.invalid");
  type("Client", "100");
  type("Instance number", "00");
  type("User", "DEMOUSER");
  type("Password", "secret");
};

describe("ConnectForm", () => {
  it("tests a filled form and shows the answer", async () => {
    const spy = vi.spyOn(sys, "testDraftConnection").mockResolvedValue({ connected: true, message: "Reached." } as Awaited<ReturnType<typeof sys.testDraftConnection>>);
    mount();
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(await screen.findByText(/^Connected\./)).toBeTruthy();
  });

  it("does not call the server while the form is empty", () => {
    const spy = vi.spyOn(sys, "testDraftConnection");
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    expect(spy).not.toHaveBeenCalled();
  });

  it("shows the error when the test fails", async () => {
    vi.spyOn(sys, "testDraftConnection").mockRejectedValue(new Error("host down"));
    mount();
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    expect(await screen.findByText("That did not work")).toBeTruthy();
    expect(screen.getByText("host down")).toBeTruthy();
  });

  it("explains why the buttons are off without the permission", () => {
    window.history.replaceState(null, "", "/s/new?fixture=1&role=viewer");
    mount();
    const btn = screen.getByRole("button", { name: "Connect system" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.title).toBeTruthy();
  });
});
