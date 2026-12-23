import { describe, expect, it } from "vitest";
import { amountsText } from "./amounts";

describe("amountsText", () => {
  it("lists each currency on its own and never adds them", () => {
    const s = amountsText({ EUR: 1234.5, ZAR: 10 }) ?? "";
    expect(s).toContain("EUR");
    expect(s).toContain("ZAR");
    expect(s.split(";").length).toBe(2);
  });
  it("returns null for no amount so only a count shows", () => {
    expect(amountsText(null)).toBeNull();
    expect(amountsText({})).toBeNull();
  });
});
