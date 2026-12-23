import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { formatModuleName } from "@/lib/format";
import { RulesHero } from "./RulesHero";

const s = vi.hoisted(() => ({ q: {} as Record<string, unknown> }));
vi.mock("./gateQueries", () => ({
  useGateReviews: () => ({ items: [], open: 0, available: false, find: () => null, q: {} }),
  useGate: () => ({ items: [], open: 0, available: false, find: () => null, mode: "enforce", blocks: () => false }),
  useGateMode: () => ({ data: undefined }),
  useGateReview: () => ({ data: undefined }),
}));
vi.mock("./queries", () => ({ useRuleCoverageMatrix: () => s.q }));

describe("RulesHero", () => {
  it("draws the coverage heatmap of the weakest objects", () => {
    s.q = { isError: false, data: { dimensions: ["completeness"], objects: [{ module: "material_master", total: 3, by_dimension: { completeness: 3 } }] } };
    render(<RulesHero />);
    expect(screen.getByRole("table", { name: "Rule coverage of the five objects with the fewest rules, by dimension" })).toBeTruthy();
    expect(screen.getByText(formatModuleName("material_master"))).toBeTruthy();
  });

  it("says so when no rule covers an object", () => {
    s.q = { isError: false, data: { dimensions: [], objects: [] } };
    render(<RulesHero />);
    expect(screen.getByRole("status").textContent).toBe("No rule covers an object yet");
  });

  it("shows loading before the read returns", () => {
    s.q = { isError: false, data: undefined };
    render(<RulesHero />);
    expect(screen.getByRole("status").textContent).toBe("Loading");
  });

  it("says the coverage could not be loaded on a failed read", () => {
    s.q = { isError: true, data: undefined };
    render(<RulesHero />);
    expect(screen.getByRole("status").textContent).toBe("Coverage could not be loaded");
  });
});
