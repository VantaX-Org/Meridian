import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { extensionsRead } from "@/lib/api/v2/fixtures/extensions";
import { Screen } from "./Screen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
});
afterEach(() => undo());

const open = (module: string, query = "") => {
  window.history.replaceState(null, "", `/o/ecc-production/${module}/extensions?fixture=1${query}`);
  return renderWithQuery(<AletheiaProvider><Screen tab="extensions" system="ecc-production" module={module} /></AletheiaProvider>);
};

describe("extensions fixture", () => {
  it("refuses modules without extensions, as the route does", () => {
    expect(() => extensionsRead("/objects/fi_gl/extensions", { run: "r" })).toThrow();
  });
  it("returns the matrix only for a record that has one", () => {
    const hit = extensionsRead("/objects/material_master/extensions", { run: "r", record: " 000000000010004711 " });
    expect(hit !== null && typeof hit === "object" && hit.record?.matrices.length).toBe(1);
  });
});

describe("Extensions tab", () => {
  it("shows the delta fields, the outliers, a blank majority and a tie", async () => {
    open("material-master");
    expect(await screen.findByText("Delta fields", {}, { timeout: 5000 })).toBeTruthy();
    // plant 3000 breaks from the batch-managed majority and holds a serial profile the others leave blank
    expect(await screen.findByLabelText("blank differs from the other extensions. Majority X", {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByLabelText("ZSER differs from the other extensions. Majority blank")).toBeTruthy();
    // the two plants of one country disagree on the commodity code: no majority, both flagged
    expect(screen.getByLabelText("84212300 differs from the other extensions. No majority")).toBeTruthy();
    expect(screen.getAllByText("Not compared").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Isando").length).toBeGreaterThan(0);
    expect(screen.getByText("Not evaluated")).toBeTruthy();
  });
  it("names a sales organisation through its company code", async () => {
    // the fixture landscape holds no customer run on this system, so the address names one
    open("sd-customer-master", "&run=run-0411");
    expect(await screen.findByLabelText("Z090 differs from the other extensions. Majority Z030", {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getAllByText("Equipment Namibia").length).toBeGreaterThan(0);
  });
  it("asks for a run when the object has none", async () => {
    open("sd-customer-master");
    expect(await screen.findByText("No run yet", {}, { timeout: 5000 })).toBeTruthy();
  });
  it("says the tab does not apply to other modules", async () => {
    open("fi-gl");
    expect(await screen.findByText("Extensions apply to material and customer master only.", {}, { timeout: 5000 })).toBeTruthy();
  });
});
