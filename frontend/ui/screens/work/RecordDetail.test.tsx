import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { RecordDetail } from "./RecordDetail";

const m = vi.hoisted(() => ({ getRecord: vi.fn(), postDecide: vi.fn(), getComments: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work")>()), getRecord: m.getRecord, postDecide: m.postDecide }));
vi.mock("@/lib/api/v2/roles", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/roles")>()), getComments: m.getComments }));

beforeEach(() => { window.history.replaceState(null, "", "/work"); m.getComments.mockResolvedValue([]); });
afterEach(() => vi.clearAllMocks());

const issue = { check_id: "MM142", severity: "critical", field: "MEINS", message: "Base unit is not allowed", current_value: "XX", suggestion: { value: "EA" }, why_it_matters: "Orders fail on a wrong unit" };
const record = (extra: Record<string, unknown> = {}) => ({
  name: "Demo bolt", status: "to_fix", assignee_email: "steward@demo.example", issues: [issue], events: [], can: { fix: true }, ...extra,
});

const mount = () => renderWithQuery(<ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><RecordDetail module="material_master" recordKey="MATNR=100" /></SheetHost></ToastHost>);
const tab = (name: string) => fireEvent.click(screen.getByRole("tab", { name: new RegExp(`^${name}`) }));

describe("RecordDetail", () => {
  it("shows the record overview", async () => {
    m.getRecord.mockResolvedValue(record());
    mount();
    expect(await screen.findByText("Demo bolt")).toBeTruthy();
    expect(screen.getByText("steward@demo.example")).toBeTruthy();
    tab("Why");
    expect(screen.getByText("Orders fail on a wrong unit")).toBeTruthy();
  });

  it("accepts the suggested value from the Fix tab", async () => {
    m.getRecord.mockResolvedValue(record());
    m.postDecide.mockResolvedValue({ updated: 1, action_id: "act-1" });
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    fireEvent.click(screen.getByTestId("fix-primary"));
    await waitFor(() => expect(m.postDecide).toHaveBeenCalledWith([{ module: "material_master", record_key: "MATNR=100", check_id: "MM142", action: "accept", value: undefined }], undefined));
  });

  it("blocks fixing for a role that cannot fix and says why", async () => {
    m.getRecord.mockResolvedValue(record({ can: { fix: false } }));
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    const b = screen.getByTestId("fix-primary") as HTMLButtonElement;
    expect(b.disabled).toBe(true);
    expect(b.title).toBe("Your role cannot fix records.");
  });

  it("says nothing is left to fix", async () => {
    m.getRecord.mockResolvedValue(record({ issues: [] }));
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    expect(screen.getByText("Nothing to fix here")).toBeTruthy();
  });

  it("retries after an error", async () => {
    m.getRecord.mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(m.getRecord).toHaveBeenCalledTimes(2));
  });
});
