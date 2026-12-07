import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { FailHeat, StackBars } from "./DepthViews";

describe("FailHeat", () => {
  it("prints every count, shades by share of the largest, and shows the none text for zero", () => {
    render(<FailHeat ariaLabel="heat" none="None" columns={[{ key: "A", label: "Plant A" }, { key: "B", label: "Plant B" }]} rows={[{ id: "r1", head: "Rule one", cells: { A: 40, B: 0 } }, { id: "r2", head: "Rule two", cells: { A: 10 } }]} />);
    const t = screen.getByRole("table", { name: "heat" });
    expect(t.querySelectorAll("td")[0].getAttribute("data-l")).toBe("4");
    expect(t.querySelectorAll("td")[1].textContent).toBe("None");
    expect(t.querySelectorAll("td")[1].getAttribute("data-l")).toBe("0");
    expect(t.querySelectorAll("td")[2].textContent).toBe("10");
    expect(screen.getByText("Plant B")).toBeTruthy();
  });
});

describe("StackBars", () => {
  it("lists one bar per group with a key and a title carrying both counts", () => {
    render(<StackBars label="by country" autoLabel="By rule" manualLabel="By person" items={[{ id: "ZAF", label: "ZAF", auto: 30, manual: 10 }, { id: "NAM", label: "NAM", auto: 5, manual: 5 }]} />);
    expect(screen.getByRole("list", { name: "by country" }).querySelectorAll("li").length).toBe(2);
    expect(screen.getByText("By rule")).toBeTruthy();
    expect(screen.getByText("ZAF").closest("li")?.getAttribute("title")).toContain("By rule 30");
  });
});
