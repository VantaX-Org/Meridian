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

  it("shows an error with a retry when the read fails, not an empty list", async () => {
    const get = vi.spyOn(admin, "getReferenceLists").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("Could not load this")).toBeTruthy();
    expect(screen.queryByText("Not loaded. Checks that need this list are skipped.")).toBeNull();
    get.mockResolvedValue([]);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect((await screen.findAllByText("Not loaded. Checks that need this list are skipped.")).length).toBe(2);
  });

  it("shows the loading state first", () => {
    vi.spyOn(admin, "getReferenceLists").mockReturnValue(new Promise(() => undefined));
    mount();
    expect(screen.getByRole("status", { name: "Loading" })).toBeTruthy();
  });

  it("lists the rows and load time of each country", async () => {
    vi.spyOn(admin, "getReferenceLists").mockResolvedValue([{ ...postal, records: 3, countries: ["DE", "ZA"], loaded_at: "2026-08-04T08:00:00Z",
      by_country: [{ country: "DE", records: 1, loaded_at: "2026-08-04T08:00:00Z" }, { country: "ZA", records: 2, loaded_at: "2026-08-01T08:00:00Z" }] }]);
    mount();
    const table = await screen.findByRole("group", { name: "Rows per country" });
    expect(within(table).getByText("DE")).toBeTruthy();
    expect(within(table).getByText("ZA")).toBeTruthy();
    expect(screen.getByText("Addresses in other countries are not judged.")).toBeTruthy();
  });

  it("replaces only the uploaded country in fixture mode", async () => {
    const before = (await admin.getReferenceLists(ID)).find((l) => l.kind === "postal-codes");
    const out = await admin.uploadReference(ID, "postal-codes", "country,postcode\nZA,2196\n");
    expect(before?.by_country?.find((c) => c.country === "DE")?.records).toBe(28140);
    expect(out.by_country?.map((c) => [c.country, c.records])).toEqual([["DE", 28140], ["GB", 15720], ["ZA", 1]]);
  });
});
