import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { GovernStrip } from "./Strip";

describe("GovernStrip", () => {
  it("shows the line and runs an action", () => {
    const run = vi.fn();
    renderWithQuery(<GovernStrip line="Twelve rules need review." empty="Nothing to say." actions={[{ id: "r", label: "Review", title: "Open the review", onClick: run }]} />);
    expect(screen.getByText("Twelve rules need review.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    expect(run).toHaveBeenCalled();
  });
  it("shows the empty sentence without a line", () => {
    renderWithQuery(<GovernStrip line={null} empty="Nothing to say." actions={[]} />);
    expect(screen.getByText("Nothing to say.")).toBeTruthy();
  });
});
