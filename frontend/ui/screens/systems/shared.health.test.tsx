import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Health, staleSync } from "./shared";
import { missed } from "@/ui/screens/insights/InsightsBoard";

/** A connection's health uses the one status tone map: healthy reads go, not the blue "low" severity. */
describe("Health", () => {
  it.each([["healthy", "go"], ["degraded", "watch"], ["unreachable", "stop"], ["auth_failed", "stop"], [null, "neutral"]] as const)("%s shows the %s tone", (value, tone) => {
    const { container } = render(<>{Health({ value })}</>);
    expect(container.querySelector(".mx-badge")?.getAttribute("data-tone")).toBe(tone);
  });
});

/** A healthy link with no sync in a week is going stale, so it reads as a watch, not go. */
describe("stale sync", () => {
  const now = Date.parse("2026-12-02T00:00:00Z");
  it("flags a healthy system with no sync in seven days or never", () => {
    expect(staleSync("healthy", "2026-10-01T00:00:00Z", now)).toBe(true);
    expect(staleSync("healthy", null, now)).toBe(true);
    expect(staleSync("healthy", "2026-11-30T00:00:00Z", now)).toBe(false);
    expect(staleSync("degraded", "2026-10-01T00:00:00Z", now)).toBe(false);
  });
  it("shows the watch tone and says why", () => {
    const { container } = render(<>{Health({ value: "healthy", lastSync: "2020-01-01T00:00:00Z" })}</>);
    const b = container.querySelector(".mx-badge");
    expect(b?.getAttribute("data-tone")).toBe("watch");
    expect(b?.textContent).toBe("Healthy, no sync in 7 days");
  });
});

describe("missed target", () => {
  it("treats a projected pass date before today as missed", () => {
    const now = Date.parse("2026-12-02T00:00:00Z");
    expect(missed("2026-11-29", now)).toBe(true);
    expect(missed("2026-12-20", now)).toBe(false);
  });
});
