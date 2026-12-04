import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { sourceConfigRead } from "@/lib/api/v2/fixtures/source-config";
import { Screen } from "./Screen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

// Fixture runs exist for material master only, so the clean case answers the read with the fixture's other-object body.
const as = vi.hoisted(() => ({ module: null as string | null }));
vi.mock("@/lib/api/v2/source-config", async (orig) => {
  const real = await orig<typeof import("@/lib/api/v2/source-config")>();
  return { ...real, getSourceConfig: (module: string, run?: string | null) => (as.module ? Promise.resolve(sourceConfigRead(`/objects/${as.module}/source-config`, { run })) : real.getSourceConfig(module, run)) };
});

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  as.module = null;
  window.history.replaceState(null, "", "/o/ecc-production/material-master/source-config?fixture=1");
});
afterEach(() => undo());

const show = () => renderWithQuery(<AletheiaProvider><Screen tab="source-config" system="ecc-production" module="material-master" /></AletheiaProvider>);

describe("Source config tab", () => {
  it("dirty: lists the append field, unknown column, unfed mandatory field with its reason, and the structure", async () => {
    show();
    expect((await screen.findAllByText("MARA.ZZPARTCLASS", {}, { timeout: 5000 })).length).toBeGreaterThan(0);
    expect(screen.getAllByText("MARA.ZZOLDMATNR").length).toBeGreaterThan(0);
    expect(screen.getAllByText("MARA.MBRSH").length).toBeGreaterThan(0);
    expect(screen.getByText(/Industry sector is required to create a material/)).toBeTruthy();
    expect(screen.getAllByText("ZMERIDIAN_PAYRT").length).toBeGreaterThan(0);
    expect(screen.getByText(/ZAMARA \(APPEND\)/)).toBeTruthy();
    expect(screen.getByText(/the bundled dictionary carries no structure rows/)).toBeTruthy();
    expect(screen.getAllByText("Live dictionary").length).toBeGreaterThan(0);
  });

  it("clean: an object without customer configuration shows the empty states", async () => {
    as.module = "sd_customer_master";
    show();
    expect(await screen.findByText("No customer fields on this object.", {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText("Every target-mandatory field has a source.")).toBeTruthy();
    expect(screen.getByText("Every extracted column is in the dictionary.")).toBeTruthy();
    expect(screen.getByText("No customer tables.")).toBeTruthy();
    expect(screen.queryByText("MARA.ZZPARTCLASS")).toBeNull();
  });
});
