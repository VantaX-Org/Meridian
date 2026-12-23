import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetEvidencePackFixture } from "@/lib/api/v2/fixtures/evidence-pack";
import { SigningKey } from "./SigningKey";

const m = vi.hoisted(() => ({ fail: false, empty: false }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/evidence", async (orig) => {
  const o = await orig<typeof import("@/lib/api/v2/evidence")>();
  return { ...o, listKeys: () => (m.fail ? Promise.reject(new Error("down")) : m.empty ? Promise.resolve({ items: [] }) : o.listKeys()) };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); m.fail = false; m.empty = false; resetEvidencePackFixture(); window.history.replaceState(null, "", "/admin?fixture=1&role=admin"); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SigningKey /></ToastHost></AletheiaProvider>);

describe("SigningKey", () => {
  it("shows the fingerprint and when the key was made", async () => {
    mount();
    expect(await screen.findByText("Fingerprint")).toBeTruthy();
    expect(screen.getByText("ed25519")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download public key" })).toBeTruthy();
  });

  it("rotates after the confirm that says old packs still verify", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Rotate" }));
    expect(await screen.findByText("Packs signed before the rotation still verify with the retired key.")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Rotate" }).at(-1) as HTMLElement);
    expect(await screen.findByText("A new signing key is active.")).toBeTruthy();
  });

  it("shows the empty state before any pack was signed", async () => {
    m.empty = true;
    mount();
    expect(await screen.findByText("No signing key yet")).toBeTruthy();
  });

  it("offers Try again after an error", async () => {
    m.fail = true;
    mount();
    m.fail = false;
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Fingerprint")).toBeTruthy();
  });

  it("disables Rotate for a role that cannot change settings", async () => {
    window.history.replaceState(null, "", "/admin?fixture=1&role=viewer");
    mount();
    expect(((await screen.findByRole("button", { name: "Rotate" })) as HTMLButtonElement).disabled).toBe(true);
  });
});
