import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { IntervalBar } from "./IntervalBar";

const tone = () => document.querySelector(".mx-ival-band")?.getAttribute("data-tone");

describe("IntervalBar", () => {
  it("draws the band, the point, the floor and the target, and names itself", () => {
    render(<IntervalBar low={0.81} high={0.97} point={0.92} floor={0.8} target={0.9} label="Precision 92%, between 81% and 97%" />);
    expect(screen.getByRole("img", { name: "Precision 92%, between 81% and 97%" })).toBeTruthy();
    expect(document.querySelector('[data-k="floor"]')).toBeTruthy();
    expect(document.querySelector('[data-k="target"]')).toBeTruthy();
    expect(tone()).toBe("go");
  });
  it("is red below the floor and amber across it", () => {
    const { rerender } = render(<IntervalBar low={0.1} high={0.4} floor={0.8} label="x" />);
    expect(tone()).toBe("stop");
    rerender(<IntervalBar low={0.6} high={0.9} floor={0.8} label="x" />);
    expect(tone()).toBe("watch");
  });
  it("shows a dash with no interval", () => {
    render(<IntervalBar low={null} high={null} label="Not judged yet" />);
    expect(screen.getByRole("img", { name: "Not judged yet" }).textContent).toBe("\u2014");
  });
});
