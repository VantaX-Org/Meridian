import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { ToastHost } from "@/ui/kit";
import { LoadFileDialog } from "./LoadFileDialog";

const m = vi.hoisted(() => ({ getExportOptions: vi.fn(), exportCleaning: vi.fn(), checkBatchWriteback: vi.fn() }));
vi.mock("@/lib/api/v2/cleaning", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/cleaning")>()), getExportOptions: m.getExportOptions, exportCleaning: m.exportCleaning }));
vi.mock("@/lib/api/v2/batches", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/batches")>()), checkBatchWriteback: m.checkBatchWriteback }));

beforeEach(() => {
  window.history.replaceState(null, "", "/work");
  m.getExportOptions.mockResolvedValue({ statuses: [{ value: "proposed", count: 4 }, { value: "approved", count: 3 }] });
});
afterEach(() => vi.clearAllMocks());

const open = (props: Partial<Parameters<typeof LoadFileDialog>[0]> = {}) =>
  renderWithQuery(<ToastHost><LoadFileDialog open onClose={() => undefined} count={3} batchId={null} {...props} /></ToastHost>);

describe("LoadFileDialog", () => {
  it("renders nothing when closed", () => {
    renderWithQuery(<ToastHost><LoadFileDialog open={false} onClose={() => undefined} count={3} batchId={null} /></ToastHost>);
    expect(screen.queryByTestId("load-dialog")).toBeNull();
  });

  it("shows the pre-check of the draft batch", async () => {
    m.checkBatchWriteback.mockResolvedValue({ bapi: 2, export_only: 1, errors: [] });
    open({ batchId: "b-1" });
    expect(await screen.findByText("2 by BAPI, 1 export only, 0 errors")).toBeTruthy();
    expect(m.checkBatchWriteback).toHaveBeenCalledWith("b-1");
  });

  it("says the safety check is not loaded without a batch or on error", async () => {
    open();
    expect(screen.getByTestId("precheck").textContent).toContain("safety check not loaded");
    m.checkBatchWriteback.mockRejectedValue(new Error("down"));
    open({ batchId: "b-2" });
    await waitFor(() => expect(screen.getAllByTestId("precheck")[1].textContent).toContain("safety check not loaded"));
  });

  it("downloads the approved values in the chosen format and closes", async () => {
    m.exportCleaning.mockResolvedValue("cleaning-approved-all.xlsx");
    const onClose = vi.fn();
    open({ onClose });
    await waitFor(() => expect((screen.getByLabelText("Status to export") as HTMLSelectElement).value).toBe("approved"));
    fireEvent.click(screen.getByLabelText("Excel workbook"));
    fireEvent.click(screen.getByTestId("load-download"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(m.exportCleaning).toHaveBeenCalledWith("xlsx", "approved");
    expect(await screen.findByText("Saved cleaning-approved-all.xlsx.")).toBeTruthy();
  });

  it("blocks the download with nothing decided and closes on Escape", () => {
    const onClose = vi.fn();
    open({ count: 0, onClose });
    const b = screen.getByTestId("load-download") as HTMLButtonElement;
    expect(b.disabled).toBe(true);
    expect(b.title).toBe("Accept or edit at least one value first");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});
