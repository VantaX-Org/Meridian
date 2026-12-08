import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as cat from "@/lib/api/v2/catalogue";
import { CatalogueScreen } from "./CatalogueScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/catalogue", async (orig) => ({ ...(await orig<typeof cat>()), getCatalogueTables: vi.fn(), getCatalogueTable: vi.fn() }));

const real = await vi.importActual<typeof cat>("@/lib/api/v2/catalogue");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/catalogue?fixture=1");
  vi.mocked(cat.getCatalogueTables).mockReset().mockImplementation(real.getCatalogueTables);
  vi.mocked(cat.getCatalogueTable).mockReset().mockImplementation(real.getCatalogueTable);
});

const show = () => renderWithQuery(<AletheiaProvider><CatalogueScreen /></AletheiaProvider>);

describe("CatalogueScreen", () => {
  it("lists the tables and opens the first one", async () => {
    show();
    expect(await screen.findByRole("group", { name: "Tables" })).toBeTruthy();
    expect(await screen.findByRole("group", { name: "Fields of the table" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "About" }));
    expect(await screen.findByText("Fields in this table")).toBeTruthy();
  });

  it("says when no table matches", async () => {
    vi.mocked(cat.getCatalogueTables).mockResolvedValueOnce({ tables: [], total: 0 } as unknown as Awaited<ReturnType<typeof cat.getCatalogueTables>>);
    show();
    expect(await screen.findByText("No tables match")).toBeTruthy();
    expect(screen.getByText("Pick a table")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(cat.getCatalogueTables).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Tables" })).toBeTruthy();
  });
});
