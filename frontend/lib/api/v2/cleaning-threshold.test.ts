import { describe, expect, it } from "vitest";
import { DEFAULT_THRESHOLD, thresholdOf, type CleanModes } from "./cleaning";

const modes = {
  default: "manual",
  default_threshold: 0.92,
  modes: [
    { module: "material_master", rule_id: null, mode: "auto", threshold: 0.88 },
    { module: "material_master", rule_id: "MM003", mode: "auto", threshold: 0.97 },
    { module: "customer_master", rule_id: null, mode: "auto", threshold: null },
  ],
} as unknown as CleanModes;

describe("thresholdOf", () => {
  it("takes the rule's own, then the object's, then the tenant default, then the built-in default", () => {
    expect(thresholdOf(modes, "material_master", "MM003")).toBe(0.97);
    expect(thresholdOf(modes, "material_master", "MM999")).toBe(0.88);
    expect(thresholdOf(modes, "customer_master")).toBe(0.92);
    expect(thresholdOf(undefined, "material_master")).toBe(DEFAULT_THRESHOLD);
    expect(DEFAULT_THRESHOLD).toBe(0.9);
  });
});
