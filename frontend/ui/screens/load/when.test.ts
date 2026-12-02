import { describe, expect, it } from "vitest";
import { setFormatPrefs } from "@/lib/format";
import { when } from "./common";
import { n0 } from "@/ui/screens/insights/shared";
import { compactCount } from "@/ui/screens/rules/format";

/** Display dates and counts go through the shared formatters, never a raw ISO slice or a fixed "en" locale. */
describe("display formatters", () => {
  it("shows a date in words, not the ISO string", () => {
    setFormatPrefs({ locale: "en-GB", timezone: "UTC" });
    expect(when("2026-01-16T08:30:00Z")).toBe("16 Jan 2026");
    expect(when(null)).toBe("");
  });
  it("groups whole numbers and compacts large counts", () => {
    expect(n0(1234567)).toMatch(/^1.234.567$/);
    expect(compactCount(1_200_000)).toMatch(/^1[.,]2/);
  });
});
