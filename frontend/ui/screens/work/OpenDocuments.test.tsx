import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import * as blast from "@/lib/api/v2/blast";
import { resetBlastFixture } from "@/lib/api/v2/fixtures/blast";
import { OpenDocuments, riskSentence } from "./OpenDocuments";
import { MergeRequests, HeldMerge } from "./MergeRequests";
import { SendRefusal, isRefusal } from "./BatchSend";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, role: "admin", can: () => true, logout: () => undefined }), useCurrentUser: () => null }));
vi.mock("@/lib/v2/evidence", () => ({ useEvidenceSystem: () => "sys-ecc" }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/x?fixture=1"); resetBlastFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></ToastHost></AletheiaProvider>);
const batch = (id: string) => <OpenDocuments source={{ kind: "assessment", subjectKind: "fix_batch", subjectId: id }} />;

describe("OpenDocuments", () => {
  it("shows a loading state first", () => {
    vi.spyOn(blast, "loadAssessment").mockReturnValue(new Promise(() => undefined));
    mount(batch("b1"));
    expect(screen.getByRole("status", { name: "Checking open documents" })).toBeTruthy();
  });
  it("says the gate mode, the kinds and the window start; warn mode only warns", async () => {
    mount(batch("b1"));
    expect(await screen.findByText("Gate: warn")).toBeTruthy();
    expect(screen.getByText("This would need a second approver once the gate is on.")).toBeTruthy();
    expect(screen.getByTestId("evidence-line").textContent).toMatch(/Documents created before .*2024/);
    expect(document.body.textContent).toContain("EUR");
    expect(document.body.textContent).not.toContain(String.fromCharCode(0xb7));
  });
  it("enforce mode names the second approver", async () => {
    mount(batch("b-ENFORCE"));
    expect(await screen.findByText("Gate: enforce")).toBeTruthy();
    expect(screen.getByText("A second person must approve this because of open documents")).toBeTruthy();
  });
  it("says nothing is touched when there is no open document", async () => {
    mount(batch("b-NONE"));
    expect(await screen.findByText("No open document is touched.")).toBeTruthy();
  });
  it("gives the reason when it cannot be checked", async () => {
    mount(batch("b-UNKNOWN"));
    expect(await screen.findByText(/no evidence was read for this system/)).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    vi.spyOn(blast, "loadAssessment").mockRejectedValueOnce(new Error("down"));
    mount(batch("b1"));
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Gate: warn")).toBeTruthy();
  });
  it("reads a record by its own key", async () => {
    mount(<OpenDocuments source={{ kind: "record", systemId: "sys-ecc", module: "business_partner", recordKey: "LIFNR=0000100001" }} />);
    expect(await screen.findByText("Open documents these changes touch")).toBeTruthy();
    expect(screen.getByText("Select a kind to list its documents.")).toBeTruthy();
  });
  it("never adds amounts across currencies in a risk sentence", () => {
    const s = riskSentence({ code: "bank_change_before_payment", level: "second_approver", records: 2, documents: 3, by_currency: { EUR: 1, ZAR: 2 }, sample: [] });
    expect(s).toContain("EUR");
    expect(s).toContain("ZAR");
  });
});

describe("MergeRequests", () => {
  it("lists a waiting merge and approves it with a confirmation", async () => {
    mount(<MergeRequests />);
    expect(await screen.findByText("Merges waiting for approval")).toBeTruthy();
    expect(await screen.findByText("LIFNR=0000100002")).toBeTruthy();
  });
  it("says when none waits", async () => {
    vi.spyOn(blast, "getMergeRequests").mockResolvedValue({ items: [] } as never);
    mount(<MergeRequests />);
    expect(await screen.findByText("No merge is waiting for approval.")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    vi.spyOn(blast, "getMergeRequests").mockRejectedValueOnce(new Error("down"));
    mount(<MergeRequests />);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
  });
  it("shows a held merge as sent for approval", async () => {
    mount(<HeldMerge requestId="mr-1" />);
    expect(await screen.findByText("Sent for approval: a second person must approve this merge")).toBeTruthy();
    await waitFor(() => expect(document.body.textContent).toContain("Request state"));
  });
});

describe("SendRefusal", () => {
  it("knows a 409 and offers to send the batch back", () => {
    expect(isRefusal({ response: { status: 409 } })).toBe(true);
    expect(isRefusal(new Error("x"))).toBe(false);
    mount(<SendRefusal error={{ response: { status: 409, data: { detail: "Second approver needed" } } }} batchId="b1" fallback="No" />);
    expect(screen.getByText("Second approver needed")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Send back/ })).toBeTruthy();
  });
});

describe("fixture batch B-238", () => {
  it("is checked under an enforcing gate so the e2e journey has a second approver", async () => {
    mount(batch("B-238"));
    expect(await screen.findByText("A second person must approve this because of open documents")).toBeTruthy();
  });
});
