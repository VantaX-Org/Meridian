import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import type { WorkRow } from "@/lib/api/v2/types";
import { DEFAULT_STATE, displayKey } from "@/lib/v2/work";
import { acceptable, FixGrid } from "./FixGrid";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/work?fixture=1"); window.sessionStorage.clear(); });
afterEach(() => { undo(); vi.clearAllMocks(); });

const row = (k: string, extra: Partial<WorkRow> = {}) =>
  ({ module: "material_master", record_key: `MATNR=${k}`, checks: ["MM142"], status: "to_fix", top_field: "MEINS", current_value: "XX", suggested_value: "EA", ...extra }) as unknown as WorkRow;
const rows = [row("A1"), row("B2", { suggested_value: null }), row("C3", { status: "proposed", new_value: "PC" })];

const mount = (p: Partial<Parameters<typeof FixGrid>[0]> = {}) => {
  const decide = vi.fn();
  const onMore = vi.fn();
  renderWithQuery(
    <AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">
      <FixGrid rows={rows} state={DEFAULT_STATE} module="material_master" drafts={[]} fullRules={[]} decide={decide}
        hasMore loadingMore={false} onMore={onMore} preview={null} setPreview={() => undefined} {...p} />
    </SheetHost></ToastHost></AletheiaProvider>,
  );
  return { decide, onMore };
};

describe("FixGrid", () => {
  it("accepts only open rows with a proposal", () => {
    expect(acceptable(rows).map((r) => r.record_key)).toEqual(["MATNR=A1"]);
  });

  it("shows proposals, drafts and rows with nothing to propose, and loads more", async () => {
    const { onMore } = mount();
    expect(await screen.findByTestId("no-proposal")).toBeTruthy();
    expect(screen.getByTestId("draft-value").textContent).toBe("PC");
    expect(screen.getByTestId("loaded-note").textContent).toBe("3 records loaded");
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(onMore).toHaveBeenCalled();
  });

  it("accepts a proposed value from the row", async () => {
    const { decide } = mount();
    fireEvent.click(await screen.findByRole("button", { name: `Accept ${displayKey("MATNR=A1")}` }));
    expect(decide).toHaveBeenCalledWith({ action: "accept", rows: [rows[0]] });
  });

  it("rejects with a reason", async () => {
    const { decide } = mount();
    fireEvent.click(await screen.findByRole("button", { name: `Reject ${displayKey("MATNR=A1")}` }));
    fireEvent.click(within(await screen.findByTestId("reject-dialog")).getByRole("button", { name: "The proposed value is wrong" }));
    expect(decide).toHaveBeenCalledWith(expect.objectContaining({ action: "reject", rows: [rows[0]] }));
  });
});
