import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { CleanFlow } from "./CleanFlow";

const sent = vi.hoisted(() => ({ calls: [] as unknown[] }));
vi.mock("@/lib/api/v2/work", async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  exportFixSheet: (q: unknown) => { sent.calls.push(q); return Promise.resolve({ filename: "fix.xlsx" }); },
}));

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }), useCurrentUser: () => null }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/o/ecc-production/material-master/clean?fixture=1"); });
afterEach(() => undo());

describe("CleanFlow", () => {
  it("shows the stepper at Fix, the auto-clean split, owners, gaps, and back and next", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><CleanFlow system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    for (const s of ["Pull", "Export to Excel", "Fix", "Import", "Re-score", "Load"]) expect(screen.getAllByText(s).length).toBeGreaterThan(0);
    expect(screen.getByText("Fixed by Meridian", { selector: "h2" })).toBeTruthy();
    expect(screen.getByText("With the business in Excel", { selector: "h2" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Auto-clean/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Needs Excel/ }));
    expect(screen.getAllByRole("button", { name: "Apply auto-clean" }).length).toBeGreaterThan(0);
    expect(screen.getByTestId("owner-gap")).toBeTruthy();
    expect(screen.getByRole("link", { name: /^Back: / }).getAttribute("href")).toMatch(/\/o\/ecc-production\/material-master\?fixture=1$/);
    expect(screen.getByRole("link", { name: "Full fix screen" }).getAttribute("href")).toContain("/work?");
    expect(screen.getByRole("button", { name: "Next: Import workbooks" })).toBeTruthy();
  });

  it("exports an owner's workbook with the record status and severity picked", async () => {
    sent.calls = [];
    renderWithQuery(<AletheiaProvider><ToastHost><CleanFlow system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    fireEvent.click((await screen.findAllByRole("button", { name: "Workbook" }))[0]);
    expect((screen.getByLabelText("Which records") as HTMLSelectElement).value).toBe("open");
    fireEvent.change(screen.getByLabelText("Which records"), { target: { value: "to_fix" } });
    fireEvent.change(screen.getByLabelText("Severity"), { target: { value: "blocking" } });
    fireEvent.click(screen.getByRole("button", { name: /^Export/ }));
    await waitFor(() => expect(sent.calls.length).toBe(1));
    expect(sent.calls[0]).toMatchObject({ status: "to_fix", severity: "blocking" });
  });

  it("builds the proposals table with ticks, the landing ruler, the country split and holds a fix", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><CleanFlow system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    expect(await screen.findByText("Proposed fixes", { selector: "h2" })).toBeTruthy();
    expect(screen.getByText(/^Where Version \d+ would land$/, { selector: "h2" })).toBeTruthy();
    expect(screen.getByText("Fixes by country", { selector: "h2" })).toBeTruthy();
    const apply = await screen.findByRole("button", { name: /^Apply \d+ fixes$/ });
    expect(apply.getAttribute("title")).toBeTruthy();
    const hold = screen.getByRole("button", { name: "Hold selected" });
    expect(hold.getAttribute("title")).toBeTruthy();
  });

  it("drafts a batch from the run's approved fixes behind a confirm", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><CleanFlow system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    const draft = await screen.findByRole("button", { name: "Draft a batch from approved fixes" });
    expect(draft.getAttribute("title")).toBeTruthy();
    await waitFor(() => expect((draft as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(draft);
    const dlg = await screen.findByRole("alertdialog", { name: "Draft a batch from approved fixes?" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Draft the batch" }));
    expect(await screen.findByText(/^Draft batch B-\d+ holds \d+ fixes\.$/)).toBeTruthy();
  });

  it("keeps the draft button off for a role without the apply right", async () => {
    window.history.replaceState(null, "", "/o/ecc-production/material-master/clean?fixture=1&role=viewer");
    renderWithQuery(<AletheiaProvider><ToastHost><CleanFlow system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    expect(((await screen.findByRole("button", { name: "Draft a batch from approved fixes" })) as HTMLButtonElement).disabled).toBe(true);
  });
});
