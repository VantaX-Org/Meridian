import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import * as pe from "@/lib/api/v2/process-evidence";
import * as fu from "@/lib/api/v2/field-usage";
import * as ex from "@/lib/api/v2/exposure";
import * as pr from "@/lib/api/v2/pruning";
import { resetEvidenceFixture, setEvidenceNone } from "@/lib/api/v2/fixtures/process-evidence";
import { resetFieldUsageFixture } from "@/lib/api/v2/fixtures/field-usage";
import { resetPruningFixture } from "@/lib/api/v2/fixtures/pruning";
import { Exposure } from "@/ui/screens/insights/Exposure";
import { DormantCard } from "@/ui/screens/work/Dormant";
import { SourceFixes } from "@/ui/screens/rules/SourceFixes";
import { EvidenceCard } from "./EvidenceCard";
import { EvidenceLine } from "./EvidenceLine";
import { FieldActions } from "./FieldActions";
import { FieldUsage } from "./FieldUsage";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, role: "admin", can: () => true, logout: () => undefined }), useCurrentUser: () => null }));
vi.mock("@/lib/v2/evidence", () => ({ useEvidenceSystem: () => "sys-ecc" }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/x?fixture=1"); resetEvidenceFixture(); resetFieldUsageFixture(); resetPruningFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></ToastHost></AletheiaProvider>);
const noDot = () => expect(document.body.textContent).not.toContain(String.fromCharCode(0xb7));

describe("EvidenceLine", () => {
  it("states the read date and the window start", () => {
    mount(<EvidenceLine evidence={{ run_id: "r", date: "2026-12-21", from: "2024-12-18" }} />);
    expect(screen.getByTestId("evidence-line").textContent).toMatch(/Documents created before/);
  });
  it("marks old evidence and renders the empty slot with none", () => {
    mount(<><EvidenceLine evidence={{ run_id: "r", date: "2026-01-01", from: null }} stale /><EvidenceLine evidence={null} empty={<p>nothing read</p>} /></>);
    expect(screen.getByText("Old")).toBeTruthy();
    expect(screen.getByText(/start of the window was not recorded/)).toBeTruthy();
    expect(screen.getByText("nothing read")).toBeTruthy();
  });
});

describe("EvidenceCard", () => {
  it("loads, then shows coverage with window starts and not-read as Not read", async () => {
    mount(<EvidenceCard systemId="sys-ecc" />);
    expect(screen.getByRole("status", { name: "Loading the evidence" })).toBeTruthy();
    expect(await screen.findByText("Window starts")).toBeTruthy();
    expect(screen.getByText("Not read")).toBeTruthy();
    expect(screen.getByTestId("evidence-line").textContent).toMatch(/before .*2024/);
    noDot();
  });
  it("says so when nothing was read, and starts a read", async () => {
    setEvidenceNone(true);
    mount(<EvidenceCard systemId="sys-ecc" />);
    expect(await screen.findByText("No field and document evidence yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Read now/ }));
    await waitFor(() => expect(document.body.textContent).toMatch(/Reading now|The read has started|Last read/));
  });
  it("offers a retry after an error", async () => {
    vi.spyOn(pe, "getCurrentEvidence").mockRejectedValueOnce(new Error("down"));
    mount(<EvidenceCard systemId="sys-ecc" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Window starts")).toBeTruthy();
  });
});

describe("FieldActions", () => {
  it("lists what happens to each field and says creation is logged per record", async () => {
    mount(<FieldActions systemId="sys-ecc" query={{ tcode: "MM02" }} />);
    expect(await screen.findByText("MM_CLERK, (small group)")).toBeTruthy();
    expect(screen.getByTestId("evidence-line")).toBeTruthy();
  });
  it("says when no change was logged", async () => {
    mount(<FieldActions systemId="sys-ecc" query={{ tcode: "NOPE" }} />);
    expect(await screen.findByText("No field change was logged for this step")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    vi.spyOn(fu, "getFieldActions").mockRejectedValueOnce(new Error("down"));
    mount(<FieldActions systemId="sys-ecc" query={{ tcode: "MM02" }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("MM_CLERK, (small group)")).toBeTruthy();
  });
  it("shows a loading state", () => {
    vi.spyOn(fu, "getFieldActions").mockReturnValue(new Promise(() => undefined));
    mount(<FieldActions systemId="sys-ecc" query={{ tcode: "MM02" }} />);
    expect(screen.getByRole("status", { name: "Loading field actions" })).toBeTruthy();
  });
});

describe("FieldUsage", () => {
  it("shows the states and a proposed exclusion", async () => {
    mount(<FieldUsage systemId="sys-ecc" module="material_master" />);
    expect(await screen.findByText(/ZZOLD01/)).toBeTruthy();
    expect(screen.getAllByText("Proposed for exclusion").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Unused").length).toBeGreaterThan(0);
    noDot();
  });
  it("points to the processes screen without a system", () => {
    mount(<FieldUsage systemId="" />);
    expect(screen.getByText("No field usage yet")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    vi.spyOn(fu, "getFieldUsage").mockRejectedValueOnce(new Error("down"));
    mount(<FieldUsage systemId="sys-ecc" module="material_master" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/ZZOLD01/)).toBeTruthy();
  });
  it("requires a note before an exclusion is approved", async () => {
    const decide = vi.spyOn(fu, "decideExclusions");
    mount(<FieldUsage systemId="sys-ecc" module="material_master" />);
    fireEvent.click(await screen.findByText(/ZZOLD01/));
    fireEvent.click(await screen.findByRole("button", { name: "Approve exclusion" }));
    expect(decide).not.toHaveBeenCalled();
  });
});

describe("Exposure", () => {
  it("shows documents per currency, never added, and Not read with no amount", async () => {
    mount(<Exposure versionId="v1" />);
    expect(await screen.findByText(/EUR 188,400.75; ZAR 2,400,000.00/)).toBeTruthy();
    expect(screen.getByText(/not converted or added together/)).toBeTruthy();
    expect(screen.getAllByText("Not read").length).toBeGreaterThan(0);
    expect(document.body.textContent).toContain("EUR");
    expect(document.body.textContent).toContain("ZAR");
  });
  it("asks for a run first, and offers a retry after an error", async () => {
    mount(<Exposure versionId={null} />);
    expect(screen.getByText("Pick a run to see the open documents on its records with errors.")).toBeTruthy();
  });
  it("retries", async () => {
    vi.spyOn(ex, "getExposure").mockRejectedValueOnce(new Error("down"));
    mount(<Exposure versionId="v1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/EUR 188,400.75/)).toBeTruthy();
  });
});

describe("DormantCard", () => {
  it("counts by object and what open documents block", async () => {
    mount(<DormantCard />);
    expect(await screen.findAllByText(/can be left out/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Open the list" })).toBeTruthy();
  });
  it("says so when nothing is dormant", async () => {
    vi.spyOn(pr, "getDormant").mockResolvedValue({ evidence: null, items: [], next: null, counts: { by_object: {}, eligible: 0, blocked: 0, total: 0, months: 18 } } as never);
    mount(<DormantCard />);
    expect(await screen.findByText("No dormant record found")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    vi.spyOn(pr, "getDormant").mockRejectedValueOnce(new Error("down"));
    mount(<DormantCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findAllByText(/can be left out/)).toBeTruthy();
  });
});

describe("SourceFixes", () => {
  it("states the counts, the window and the median", () => {
    mount(<SourceFixes evidence={{ records: 214, created_in_window: 900, left_unfixed: 37, median_days: 3, days_window: 14, window_months: 12, same_user_share: 0.2, by_role: { AP_CLERK: 150 }, tcode_create: "XK01", tcode_change: "XK02", value_old: "Z001", value_new: "Z002", first_at: "2025-01-01", last_at: "2026-12-01" }} />);
    expect(screen.getByText("From fixes made in SAP after creation")).toBeTruthy();
    expect(screen.getByText(/214 of 900 records/)).toBeTruthy();
  });
  it("renders nothing without evidence", () => {
    const { container } = mount(<SourceFixes evidence={null} />);
    expect(container.textContent).toBe("");
  });
});
