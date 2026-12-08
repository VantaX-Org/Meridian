import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { ByCountryCard } from "./FindingsDepth";

const d = vi.hoisted(() => ({ rules: {} as Record<string, unknown> }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/depth-d", () => ({ getByCountry: async () => ({ version_id: "v", rules: d.rules, truncated: false }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/findings"); });
afterEach(() => undo());

describe("by-country card", () => {
  it("lists countries per rule and counts unknown separately", async () => {
    d.rules = { MM021: { total: 7, unknown: 2, countries: [{ country: "ZA", rows: 5 }] } };
    renderWithQuery(<AletheiaProvider><ByCountryCard /></AletheiaProvider>);
    expect(await screen.findByText("ZA South Africa 5")).toBeTruthy();
    expect(screen.getByText("Unknown 2")).toBeTruthy();
  });

  it("has an honest empty state", async () => {
    d.rules = {};
    renderWithQuery(<AletheiaProvider><ByCountryCard /></AletheiaProvider>);
    expect(await screen.findByText("No failing rows")).toBeTruthy();
  });
});
