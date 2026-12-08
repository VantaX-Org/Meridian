import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { Panel, isDenied } from "./shared";

const q = (over: object) => ({ isLoading: false, isError: false, error: null, data: undefined, refetch: vi.fn(), ...over });

describe("move shared", () => {
  it("detects a 403", () => {
    expect(isDenied({ response: { status: 403 } })).toBe(true);
    expect(isDenied({ status: 500 })).toBe(false);
  });
  it("Panel shows the body, empty state, denied and error with retry", () => {
    const { rerender } = render(<Panel q={q({ data: [1] })} what="x">{(d: number[]) => <p>{d.length} item</p>}</Panel>);
    expect(screen.getByText("1 item")).toBeTruthy();
    rerender(<Panel q={q({ data: [] })} what="x" isEmpty={(d: number[]) => d.length === 0} empty={{ heading: "Nothing here" }}>{() => null}</Panel>);
    expect(screen.getByText("Nothing here")).toBeTruthy();
    rerender(<Panel q={q({ isError: true, error: { status: 403 } })} what="the plan">{() => null}</Panel>);
    expect(screen.getByText("You do not have access to the plan")).toBeTruthy();
    const refetch = vi.fn();
    rerender(<Panel q={q({ isError: true, refetch })} what="the plan">{() => null}</Panel>);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });
});
