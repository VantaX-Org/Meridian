import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { TermSheet } from "./TermSheet";

vi.mock("./TermDetail", () => ({ TermDetail: ({ id }: { id: string }) => <p>term {id}</p> }));

describe("TermSheet", () => {
  it("opens the term named by the sheet argument", () => {
    render(<TermSheet arg="gt-meins" />);
    expect(screen.getByText("term gt-meins")).toBeTruthy();
  });

  it("renders nothing without a term id", () => {
    const { container } = render(<TermSheet arg={undefined} />);
    expect(container.textContent).toBe("");
    render(<TermSheet arg="" />);
    expect(screen.queryByText(/term/)).toBeNull();
  });
});
