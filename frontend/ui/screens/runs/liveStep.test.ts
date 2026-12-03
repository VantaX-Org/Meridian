import { describe, expect, it } from "vitest";
import { liveStep } from "./util";

/** A run that is still working never shows Compare as current or every step as done. */
describe("liveStep", () => {
  it("holds a live run at re-score", () => {
    expect(liveStep("compare", true)).toBe("score");
    expect(liveStep("clean", true)).toBe("clean");
    expect(liveStep(null, true)).toBeNull();
  });
  it("leaves a finished run on its recorded step", () => {
    expect(liveStep("compare", false)).toBe("compare");
  });
});
