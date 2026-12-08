import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { GoldenSheet } from "./GoldenSheet";

const s = vi.hoisted(() => ({ q: {} as Record<string, unknown>, refetch: vi.fn() }));
vi.mock("@/lib/v2/mdm-queries", () => ({ useGoldenRecord: () => s.q }));

const record = { id: "g1", sap_object_key: "MATNR=000123", status: "golden", overall_confidence: 0.92, promoted_at: "2026-12-01T00:00:00Z", golden_fields: { MTART: "FERT", MATKL: "001" } };

beforeEach(() => { s.refetch.mockClear(); window.history.replaceState(null, "", "/mdm?fixture=1"); });

describe("GoldenSheet", () => {
  it("shows the record summary and links to the full record", () => {
    s.q = { isLoading: false, isError: false, data: record, refetch: s.refetch };
    render(<GoldenSheet id="g1" />);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("MATNR=000123");
    expect(screen.getByText("FERT")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the record" }).getAttribute("href")).toContain("/mdm/golden/g1");
  });

  it("shows a skeleton while loading", () => {
    s.q = { isLoading: true, isError: false, data: undefined, refetch: s.refetch };
    render(<GoldenSheet id="g1" />);
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
  });

  it("retries when the record could not be loaded", () => {
    s.q = { isLoading: false, isError: true, data: undefined, refetch: s.refetch };
    render(<GoldenSheet id="g1" />);
    expect(screen.getByText("The golden record could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});
