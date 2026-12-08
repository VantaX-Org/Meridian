import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { FailedReads } from "./FailedReads";

describe("FailedReads", () => {
  it("renders nothing while every read is fine", () => {
    const { container } = render(<FailedReads qs={[{ isError: false, refetch: vi.fn() }]} />);
    expect(container.textContent).toBe("");
  });

  it("renders nothing with no reads at all", () => {
    const { container } = render(<FailedReads qs={[]} />);
    expect(container.textContent).toBe("");
  });

  it("shows one banner and retries only the reads that failed", () => {
    const good = vi.fn();
    const bad = vi.fn();
    render(<FailedReads qs={[{ isError: false, refetch: good }, { isError: true, refetch: bad }]} />);
    expect(screen.getByText("This could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(bad).toHaveBeenCalledTimes(1);
    expect(good).not.toHaveBeenCalled();
  });
});
