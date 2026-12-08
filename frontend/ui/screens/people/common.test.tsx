import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import type { UseQueryResult } from "@tanstack/react-query";
import { Gate } from "./common";

const q = (over: Partial<UseQueryResult<string>>) => ({ isPending: false, isError: false, data: undefined, refetch: vi.fn(), ...over }) as unknown as UseQueryResult<string>;

describe("people Gate", () => {
  it("renders the body with the data", () => {
    render(<Gate q={q({ data: "Demo Steward" })} label="Loading">{(d) => <p>{d}</p>}</Gate>);
    expect(screen.getByText("Demo Steward")).toBeTruthy();
  });

  it("shows a skeleton while loading", () => {
    render(<Gate q={q({ isPending: true })} label="Loading people">{() => <p>body</p>}</Gate>);
    expect(screen.queryByText("body")).toBeNull();
    expect(screen.getByLabelText("Loading people")).toBeTruthy();
  });

  it("shows the error and retries", () => {
    const refetch = vi.fn();
    render(<Gate q={q({ isError: true, refetch })} label="Loading">{() => <p>body</p>}</Gate>);
    expect(screen.getByText("This could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });
});
