import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { RejectedRows } from "./RejectedRows";

const saved = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work")>()), saveBlob: saved }));

const row = { sheet: "MARA", row: 14, table: "MARA", key: "000000000010099", field: "MEINS", reason: "No record in the run has this key." };

describe("RejectedRows", () => {
  it("renders nothing with no rows and no fix", () => {
    const { container } = renderWithQuery(<RejectedRows rows={[]} />);
    expect(container.textContent).toBe("");
  });

  it("lists each unmatched row with the field text and downloads them as CSV", () => {
    renderWithQuery(<RejectedRows rows={[row, { ...row, row: 0, key: "X1" }]} fix="Correct the keys and upload again." />);
    expect(screen.getByText(/Correct the keys and upload again\./)).toBeTruthy();
    expect(screen.getByRole("group", { name: "Rows the upload could not match" })).toBeTruthy();
    expect(screen.getByText("000000000010099")).toBeTruthy();
    expect(screen.getByText("Not located")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Download the rejected rows" }));
    expect(saved).toHaveBeenCalledWith(expect.any(Blob), "rejected_rows.csv");
  });
});
