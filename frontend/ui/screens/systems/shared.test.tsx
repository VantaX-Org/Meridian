import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { envLabel, errMsg, Gate, typeLabel } from "./shared";

const q = (o: Partial<{ isLoading: boolean; isError: boolean; data: string | undefined }>, refetch = vi.fn()) =>
  ({ isLoading: false, isError: false, data: undefined, refetch, ...o });

describe("systems shared", () => {
  it("renders the data", () => {
    render(<Gate q={q({ data: "rows" })}>{(d) => <p>{d}</p>}</Gate>);
    expect(screen.getByText("rows")).toBeTruthy();
  });

  it("shows the empty state on failure when one is given", () => {
    render(<Gate q={q({ isError: true })} empty={{ heading: "Nothing yet" }}>{() => null}</Gate>);
    expect(screen.getByText("Nothing yet")).toBeTruthy();
  });

  it("shows the error with a retry otherwise", () => {
    const refetch = vi.fn();
    render(<Gate q={q({ isError: true }, refetch)}>{() => null}</Gate>);
    expect(screen.getByText("Could not load this")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("names types, environments and errors", () => {
    expect(typeLabel("ecc")).toBe("SAP ECC");
    expect(envLabel("PRD")).toBe("Production");
    expect(errMsg(new Error("x"))).toBe("x");
    expect(errMsg(null)).toBe("Something went wrong. Try again.");
  });
});
