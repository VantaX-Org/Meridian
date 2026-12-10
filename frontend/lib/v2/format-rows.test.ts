import { describe, expect, it } from "vitest";
import { rowsText } from "./format";

describe("rowsText", () => {
  it("shows done / total when the total is known", () => expect(rowsText(1200, 5000)).toBe("1,200 / 5,000"));
  it("shows only the rows done when the total is unknown", () => {
    expect(rowsText(1200, null)).toBe("1,200");
    expect(rowsText(1200, 0)).toBe("1,200");
    expect(rowsText(1200)).toBe("1,200");
  });
});
