import { describe, expect, it } from "vitest";
import { noGainText } from "./ScoreStrip";

const s = (score: number | null, raw: number | null, cap: number | null) => ({ score, raw_score: raw, cap_level: cap });

describe("noGainText", () => {
  it("is null when the projection moves the score or nothing is drafted", () => {
    expect(noGainText(s(70, 71.8, 70), s(78, 78, null))).toBeNull();
    expect(noGainText(s(70, 71.8, 70), null)).toBeNull();
  });
  it("names the gate that still holds the score", () => {
    expect(noGainText(s(70, 71.8, 70), s(70, 74, 70))).toMatch(/70 gate in place.*stays at 70/);
  });
  it("names the measured move when no gate holds", () => {
    expect(noGainText(s(82, 82.1, null), s(82, 82.4, null))).toMatch(/moves from .* to .* stays at 82/);
  });
  it("says the score does not change otherwise", () => {
    expect(noGainText(s(82, 82, null), s(82, 82, null))).toMatch(/do not change the shown score of 82/);
  });
});
