import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { ConfigLandscapeCard, DiscoverRecordsCard, ModuleAlignmentCard, parseRecords } from "./LandscapeConfig";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/systems?fixture=1"); });
afterEach(() => undo());

const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

describe("parseRecords", () => {
  it("reads a JSON array and CSV with a header", () => {
    expect(parseRecords('[{"BUKRS":"1000"}]')).toEqual([{ BUKRS: "1000" }]);
    expect(parseRecords("BUKRS,WERKS\n1000,1100\n2000,2100")).toEqual([{ BUKRS: "1000", WERKS: "1100" }, { BUKRS: "2000", WERKS: "2100" }]);
    expect(parseRecords("  ")).toEqual([]);
  });
});

describe("landscape configuration", () => {
  it("lists the configuration load of every system", async () => {
    wrap(<ConfigLandscapeCard />);
    expect(await screen.findByText("Loaded with gaps")).toBeTruthy();
  });

  it("drills alignment by module", () => {
    wrap(<ModuleAlignmentCard />);
    expect(screen.getByLabelText("Module")).toBeTruthy();
  });

  it("gates discovery behind a confirm with a tooltip", () => {
    wrap(<DiscoverRecordsCard />);
    expect(screen.getByRole("button", { name: "Discover" }).getAttribute("title")).toBeTruthy();
    expect(screen.getByText(/1 rows read/)).toBeTruthy();
  });
});
