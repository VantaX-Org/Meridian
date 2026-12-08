import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { Lead } from "./Lead";

describe("Lead chart", () => {
  it("draws the bars with the sentence that reads them", () => {
    render(<Lead tab="rules" title="Passing and failing" sentence="1 of 3 fail." bars={[{ id: "p", label: "Passing", value: 2, tone: "good" }, { id: "f", label: "Failing", value: 1, tone: "bad" }]} />);
    expect(screen.getByTestId("lead-rules")).toBeTruthy();
    expect(screen.getByText("1 of 3 fail.")).toBeTruthy();
    expect(screen.getByText("Passing")).toBeTruthy();
  });

  it("draws nothing when every bar is zero", () => {
    const { container } = render(<Lead tab="rules" title="t" sentence="s" bars={[{ id: "p", label: "Passing", value: 0 }]} />);
    expect(container.innerHTML).toBe("");
  });
});
