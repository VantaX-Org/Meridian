import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { Gate, humanize, pct, verdictLabel, when } from "./common";

describe("load common", () => {
  it("humanizes ids and leaves labels alone", () => {
    expect(humanize("fi_gl")).not.toBe("fi_gl");
    expect(humanize("Material master")).toBe("Material master");
  });
  it("formats gaps, verdicts and dates", () => {
    expect(pct(null)).toBe("n/a");
    expect(when(null)).toBe("");
    expect(verdictLabel("go")).toBe("Go");
    expect(verdictLabel("no_go")).toBe("No-go");
    expect(verdictLabel(undefined)).toBe("Not assessed");
  });
  it("Gate shows the error with a retry, and the body when loaded", () => {
    let n = 0;
    const { rerender } = render(<Gate loading={false} error retry={() => { n += 1; }} what="the plan"><p>body</p></Gate>);
    expect(screen.getByText("the plan could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(n).toBe(1);
    rerender(<Gate loading={false} error={false} what="the plan"><p>body</p></Gate>);
    expect(screen.getByText("body")).toBeTruthy();
  });
});
