import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { StatTile, deltaOf } from "./StatTile";

describe("StatTile delta", () => {
  it("tones a rise good when higher is better and bad when lower is better", () => {
    expect(deltaOf(2, "+2")).toEqual({ text: "+2", dir: "up", tone: "good" });
    expect(deltaOf(2, "+2", false)).toEqual({ text: "+2", dir: "up", tone: "bad" });
    expect(deltaOf(-1, "-1", false)).toEqual({ text: "-1", dir: "down", tone: "good" });
    expect(deltaOf(0, "0")).toEqual({ text: "0" });
    expect(deltaOf(null, "x")).toBeNull();
  });

  it("renders the change beside the value with an arrow", () => {
    const { container } = render(<StatTile label="Data quality score" value="81" delta={deltaOf(3, "+3 since the last run")} note="Previous run scored 78" />);
    const d = container.querySelector(".mx-kpi-d");
    expect(d?.getAttribute("data-tone")).toBe("good");
    expect(d?.textContent).toContain("+3 since the last run");
    expect(d?.textContent).toContain("\u2191");
  });
});
