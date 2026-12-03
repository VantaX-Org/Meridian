import { describe, expect, it, vi } from "vitest";
import { render } from "@testing-library/react";
import { cycleHints } from "@/ui/screens/home/links";
import { JobHairline } from "./JobHairline";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/next/live-runs", () => ({
  useLiveRuns: () => ({
    runs: [
      { id: "j1", label: "Material master", status: "running", pct: 58, eta_s: null, queue_position: null, version_id: "other" },
      { id: "j2", label: "Customer master", status: "running", pct: 12, eta_s: null, queue_position: null, version_id: "this" },
    ],
  }),
}));

describe("steppers show the right step", () => {
  it("a run page shows only its own run's progress", () => {
    const { container } = render(<JobHairline only="this" />);
    expect(container.textContent).toContain("Customer master");
    expect(container.textContent).not.toContain("Material master");
    expect(container.textContent).not.toContain("58%");
  });

  it("without a run, every live run shows", () => {
    const { container } = render(<JobHairline />);
    expect(container.textContent).toContain("Material master");
    expect(container.textContent).toContain("Customer master");
  });

  it("explains a pull step on an object that was already scored", () => {
    expect(cycleHints({ step: "pull", composite_score: 81 })?.pull).toBe("Scored before, data out of date: pull again");
    expect(cycleHints({ step: "pull", composite_score: null })).toBeUndefined();
    expect(cycleHints({ step: "clean", composite_score: 81 })).toBeUndefined();
  });
});
