import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Health } from "./shared";

/** A connection's health uses the one status tone map: healthy reads go, not the blue "low" severity. */
describe("Health", () => {
  it.each([["healthy", "go"], ["degraded", "watch"], ["unreachable", "stop"], ["auth_failed", "stop"], [null, "neutral"]] as const)("%s shows the %s tone", (value, tone) => {
    const { container } = render(<>{Health({ value })}</>);
    expect(container.querySelector(".mx-badge")?.getAttribute("data-tone")).toBe(tone);
  });
});
