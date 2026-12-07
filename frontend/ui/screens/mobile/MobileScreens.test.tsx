import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { stubPhone } from "@/ui/testing/phone-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Flowboard } from "@/ui/screens/home/Flowboard";
import { AletheiaPage } from "@/ui/screens/aletheia/AletheiaPage";
import { MobileAletheia } from "./MobileAletheia";
import { MobileFinding } from "./MobileFinding";
import { FindingsRoute } from "./MobileFindings";
import { MobileApprove } from "./MobileApprove";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const accept = vi.fn(async () => ({ accepted: 40, draft_batch_id: "b1" }));
const approve = vi.fn(async () => ({}));
const sendBack = vi.fn(async () => ({}));
const patch = vi.fn(async () => ({}));
let denied = false;
let can = true;

vi.mock("@/lib/api/v2/findings", async (orig) => ({
  ...(await orig<object>()),
  getFindings: vi.fn(async () => {
    if (denied) throw { response: { status: 403 } };
    return { total: 1, findings: [{ id: "f1", version_id: "v1", module: "MARA", check_id: "c1", severity: "high", dimension: "completeness", affected_count: 40, total_count: 100, pass_rate: 0.6, remediation_text: "Fill the base unit", business_name: "Base unit missing" }] };
  }),
}));
vi.mock("@/lib/api/v2/work", async (orig) => ({
  ...(await orig<object>()),
  getGroups: vi.fn(async () => ({ version_id: "v1", built: true, total: 1, groups: [{ check_id: "c1", module: "MARA", version_id: "v1", severity: "high", dimension: "completeness", message: "m", field: "MARA.MEINS", records: 40, population: 100, proposed: 0, open: 40, suggested_value: "EA", suggestion_basis: "rule", suggestion_share: 0.9 }] })),
  postAcceptAll: (...a: unknown[]) => accept(...(a as [])),
  postApproveBatch: (...a: unknown[]) => approve(...(a as [])),
  postSendBack: (...a: unknown[]) => sendBack(...(a as [])),
}));
vi.mock("@/lib/api/remediation", async (orig) => ({
  ...(await orig<object>()),
  getBatchDiff: vi.fn(async () => ({ records: [{ record_key: "M1", table: "MARA", changes: [{ field: "MARA.MEINS", before: null, after: "EA", rule: "Base unit rule" }] }] })),
  patchItem: (...a: unknown[]) => patch(...(a as [])),
}));
vi.mock("@/lib/api/v2/batches", async (orig) => ({
  ...(await orig<object>()),
  getBatch: vi.fn(async () => ({ batch: {}, items: [{ id: "i1", record_key: "M1", field: "MARA.MEINS", current_value: null, proposed_value: "EA" }] })),
}));
vi.mock("@/lib/v2/approvals-queries", async (orig) => ({
  ...(await orig<object>()),
  useBatches: () => ({ isLoading: false, rows: [{ id: "bt1", label: "B-1", name: "Units", status: "draft", owner: "Demo Steward", ownerId: "u1", records: 1, modules: ["MARA"], createdAt: "2026-12-01" }] }),
}));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<object>()), useCan: () => () => can }));

let undoLayout: () => void = () => undefined;
let undoPhone: () => void = () => undefined;
beforeEach(() => { undoLayout = stubLayout(390, 800); undoPhone = stubPhone(390); denied = false; can = true; vi.clearAllMocks(); window.history.replaceState(null, "", "/?fixture=1"); });
afterEach(() => { undoLayout(); undoPhone(); });

const wrap = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);
const primaries = () => document.querySelectorAll('.mx-btn[data-variant="primary"]').length;

describe("MobileHome through Flowboard at 390px", () => {
  it("shows the score and one primary next action above the object list", async () => {
    wrap(<Flowboard />);
    const root = await screen.findByTestId("mobile-home");
    expect(screen.getByTestId("stage-score")).toBeTruthy();
    expect(primaries()).toBe(1);
    expect(root.querySelector(".mx-btn")?.getAttribute("title")).toBeTruthy();
    expect(root.querySelectorAll(".mx-m-row").length).toBeGreaterThan(0);
    expect(document.querySelector(".mx-hf-col")).toBeNull();
  });
});

describe("MobileAletheia", () => {
  it("asks a suggestion and clears the draft on submit", () => {
    const onAsk = vi.fn();
    wrap(<MobileAletheia label="All" thread={[]} suggestions={["What needs me first?"]} onAsk={onAsk} />);
    expect(screen.getByText("Nothing asked yet")).toBeTruthy();
    expect(primaries()).toBe(1);
    const input = screen.getByLabelText("Your question") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Why?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(onAsk).toHaveBeenCalledWith("Why?");
    expect(input.value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "What needs me first?" }));
    expect(onAsk).toHaveBeenCalledWith("What needs me first?");
  });
  it("replaces the desktop page on a phone", async () => {
    wrap(<AletheiaPage />);
    expect(await screen.findByTestId("mobile-aletheia")).toBeTruthy();
  });
});

describe("FindingsRoute on a phone", () => {
  it("lists one card per finding linking to its screen, with severity and failing count", async () => {
    wrap(<FindingsRoute />);
    const a = (await screen.findByText("Base unit missing")).closest("a") as HTMLAnchorElement;
    expect(a.getAttribute("href")).toMatch(/^\/work\/findings\/f1/);
    expect(a.textContent).toMatch(/High/);
    expect(a.textContent).toMatch(/40 failing/);
    expect(document.querySelector('[data-testid="mobile-findings"]')).toBeTruthy();
  });
});

describe("MobileFinding", () => {
  it("prefills the suggestion, shows code with description, and accepts through Confirm", async () => {
    wrap(<MobileFinding id="f1" />);
    const input = (await screen.findByDisplayValue("EA")) as HTMLInputElement;
    expect(input).toBeTruthy();
    expect(document.querySelector(".mx-fieldchip")?.textContent).toMatch(/MEINS/);
    expect(document.querySelector(".mx-fieldchip")?.textContent?.length).toBeGreaterThan("MEINS".length);
    expect(primaries()).toBe(1);
    document.querySelectorAll(".mx-m-bar .mx-btn").forEach((b) => expect(b.getAttribute("title")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "Accept the suggestion" }));
    const dlg = screen.getByRole("alertdialog");
    fireEvent.click(dlg.querySelector('[data-variant="primary"]') as HTMLElement);
    await waitFor(() => expect(accept).toHaveBeenCalledWith("c1", "v1"));
  });
  it("says so when the finding is not open", async () => {
    wrap(<MobileFinding id="nope" />);
    expect(await screen.findByText("This finding is no longer open")).toBeTruthy();
  });
  it("shows the denied state on 403", async () => {
    denied = true;
    wrap(<MobileFinding id="f1" />);
    await waitFor(() => expect(document.querySelector('[data-testid="mobile-finding"]')).toBeNull());
    expect(document.body.textContent).not.toMatch(/could not be loaded/);
  });
});

describe("MobileApprove", () => {
  it("shows before and after, saves an edit and approves through Confirm", async () => {
    wrap(<MobileApprove batch="bt1" />);
    const after = (await screen.findByDisplayValue("EA")) as HTMLInputElement;
    expect(screen.getByText("Blank")).toBeTruthy();
    expect(primaries()).toBe(1);
    fireEvent.change(after, { target: { value: "KG" } });
    fireEvent.click(screen.getByRole("button", { name: "Save this value" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("bt1", "i1", "KG"));
    fireEvent.click(screen.getAllByRole("button", { name: "Approve" })[0]);
    fireEvent.click(screen.getByRole("alertdialog").querySelector('[data-variant="primary"]') as HTMLElement);
    await waitFor(() => expect(approve).toHaveBeenCalledWith("bt1", false));
  });
  it("requires a reason to send back", async () => {
    wrap(<MobileApprove batch="bt1" />);
    await screen.findByDisplayValue("EA");
    fireEvent.click(screen.getByRole("button", { name: "Send back" }));
    fireEvent.click(screen.getByRole("alertdialog").querySelector('[data-variant="primary"]') as HTMLElement);
    expect(sendBack).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Wrong unit" } });
    fireEvent.click(screen.getByRole("alertdialog").querySelector('[data-variant="primary"]') as HTMLElement);
    await waitFor(() => expect(sendBack).toHaveBeenCalledWith("bt1", "Wrong unit"));
  });
});
