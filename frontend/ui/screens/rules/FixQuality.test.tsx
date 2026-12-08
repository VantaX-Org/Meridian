import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { FixQuality } from "./FixQuality";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/rules?view=fix-drafts&fixture=1"); });
afterEach(() => undo());

describe("fix quality panel", () => {
  it("shows coverage, acceptance and a verdict per confidence band", async () => {
    renderWithQuery(<FixQuality />);
    expect(await screen.findByText("Issues with a proposed fix")).toBeTruthy();
    expect(screen.getByText("612 of 1840 open issues")).toBeTruthy();
    expect(screen.getByText("299 of 410 decided fixes")).toBeTruthy();
    const bands = within(screen.getByRole("group", { name: "Calibration by confidence band" }));
    expect(bands.getByText("Calibrated")).toBeTruthy();
    expect(bands.getByText("Underconfident")).toBeTruthy();
    expect(bands.getByText("Overconfident")).toBeTruthy();
    const rules = within(screen.getByRole("group", { name: "Fix quality per rule" }));
    expect(rules.getByText("MM-014")).toBeTruthy();
  });

  it("switches object and says when a band has too few decisions", async () => {
    renderWithQuery(<FixQuality />);
    fireEvent.change(await screen.findByLabelText("Object"), { target: { value: "sd_customer_master" } });
    expect(await screen.findByText("96 of 420 open issues")).toBeTruthy();
    expect(within(screen.getByRole("group", { name: "Calibration by confidence band" })).getAllByText("Too few decisions").length).toBe(3);
  });
});
