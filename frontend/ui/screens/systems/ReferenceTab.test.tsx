import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as admin from "@/lib/api/v2/admin";
import type { ReferenceList } from "@/lib/api/system-objects";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { ReferenceTab } from "./ReferenceTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ReferenceTab id={ID} /></ToastHost></AletheiaProvider>);
const postal = { kind: "postal-codes", records: 120, countries: ["ZA"] } as unknown as ReferenceList;

describe("ReferenceTab", () => {
  it("removes a loaded list after confirming", async () => {
    vi.spyOn(admin, "getReferenceLists").mockResolvedValue([postal]);
    const del = vi.spyOn(admin, "deleteReference").mockResolvedValue(undefined as never);
    mount();
    expect(await screen.findByText("Postal codes")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    const dlg = await screen.findByRole("alertdialog", { name: "Remove this reference list?" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(ID, "postal-codes"));
  });

  it("says when a list is not loaded", async () => {
    vi.spyOn(admin, "getReferenceLists").mockResolvedValue([]);
    mount();
    expect((await screen.findAllByText("Not loaded. Checks that need this list are skipped.")).length).toBe(2);
  });

  it("falls back to the empty state when the read fails", async () => {
    vi.spyOn(admin, "getReferenceLists").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("No reference files yet")).toBeTruthy();
  });
});
