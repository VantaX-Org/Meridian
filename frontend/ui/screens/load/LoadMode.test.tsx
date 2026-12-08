import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { LoadMode, useLoadMode } from "./LoadMode";

function Host({ last }: { last?: string }) {
  const load = useLoadMode(last);
  return <><LoadMode load={load} /><p data-testid="why">{load.why}</p><p data-testid="opts">{JSON.stringify(load.opts)}</p></>;
}

describe("LoadMode", () => {
  it("loads everything by default", () => {
    render(<Host />);
    expect(screen.getByRole("radio", { name: "Everything" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByTestId("why").textContent).toBe("");
  });
  it("asks for a date for changes only, and prefills the last load", () => {
    const { unmount } = render(<Host />);
    fireEvent.click(screen.getByRole("radio", { name: "Only changes since" }));
    expect(screen.getByTestId("why").textContent).toBe("Pick the date the changes start from.");
    unmount();
    render(<Host last="2026-11-30T10:00:00Z" />);
    fireEvent.click(screen.getByRole("radio", { name: "Only changes since" }));
    expect(screen.getByTestId("why").textContent).toBe("");
    expect(screen.getByTestId("opts").textContent).toContain("2026-11-30");
    expect(screen.getByText("Prefilled with the last load date.")).toBeTruthy();
  });
});
