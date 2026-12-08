import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ExportOptions, useExportOptions } from "./ExportOptions";

function Harness({ status }: { status?: boolean }) {
  const o = useExportOptions();
  return <><ExportOptions o={o} status={status} /><output data-testid="q">{JSON.stringify(o.query)}</output></>;
}

describe("ExportOptions", () => {
  it("defaults to open records of every severity and feeds the query", () => {
    render(<Harness />);
    expect(screen.getByTestId("q").textContent).toBe('{"status":"open"}');
    fireEvent.change(screen.getByLabelText("Which records"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Severity"), { target: { value: "blocking" } });
    expect(screen.getByTestId("q").textContent).toBe('{"status":"all","severity":"blocking"}');
  });

  it("hides the status choice for single-status exports", () => {
    render(<Harness status={false} />);
    expect(screen.getByTestId("export-options")).toBeTruthy();
    expect(screen.queryByLabelText("Which records")).toBeNull();
    expect(screen.getByLabelText("Severity")).toBeTruthy();
  });
});
