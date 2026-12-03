import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { Waterfall } from "./BarList";

describe("Waterfall", () => {
  it("starts each bar where the previous one ended and closes with the total", () => {
    render(<Waterfall label="Steps" total={{ label: "Total", display: "10" }} items={[
      { id: "a", label: "A", value: 6, display: "6" },
      { id: "b", label: "B", value: -4, display: "-4" },
    ]} />);
    const rows = [...screen.getByRole("list", { name: "Steps" }).querySelectorAll("li")];
    const bar = (i: number) => (rows[i].querySelector(".mx-bar > span") as HTMLElement).style;
    expect(bar(0).marginInlineStart).toBe("0%");
    expect(bar(0).inlineSize).toBe("60%");
    expect(bar(1).marginInlineStart).toBe("60%");
    expect(bar(1).inlineSize).toBe("40%");
    expect(rows[2].textContent).toContain("Total");
  });
});
