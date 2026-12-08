import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import type { LineageGraph as Lineage } from "@/lib/api/v2/lineage";
import { LineageGraph } from "./LineageGraph";

const graph = {
  start: "MM142",
  nodes: [
    { id: "MARA", label: "MARA", description: "General material data", depth: 0 },
    { id: "MM142", label: "MM142", description: null, depth: 1 },
  ],
  edges: [{ source: "MARA", target: "MM142" }],
} as unknown as Lineage;

describe("LineageGraph", () => {
  it("draws every node of the lineage", () => {
    render(<LineageGraph graph={graph} />);
    const svg = screen.getByRole("img", { name: "Lineage graph" });
    expect(svg.textContent).toContain("MARA");
    expect(svg.textContent).toContain("MM142");
  });

  it("draws an empty graph without nodes", () => {
    render(<LineageGraph graph={{ ...graph, nodes: [], edges: [] } as unknown as Lineage} />);
    expect(screen.getByRole("img", { name: "Lineage graph" }).textContent).not.toContain("MARA");
  });
});
