import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ImpactCard } from "./Impact";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/o/ecc/material_master?fixture=1"); });
afterEach(() => undo());

describe("ImpactCard", () => {
  it("lists the KPIs, processes and features a run's failures reach, with the unmapped rules", async () => {
    renderWithQuery(<ImpactCard runId="d3229ded-0708-4967-9dfb-1b7f4fada953" />);
    const table = await screen.findByRole("group", { name: "What this run's failures reach" });
    expect(within(table).getAllByText("KPI").length).toBe(2);
    expect(within(table).getAllByText("Feature").length).toBe(2);
    expect(within(table).getByText("Cost at risk")).toBeTruthy();
    expect(screen.getByText("Not placed in the lineage model: FX-ORPHAN-1")).toBeTruthy();
  });

  it("asks for a run when there is none", () => {
    renderWithQuery(<ImpactCard runId={null} />);
    expect(screen.getByText("Pick a run to see what its failing rules reach.")).toBeTruthy();
  });
});
