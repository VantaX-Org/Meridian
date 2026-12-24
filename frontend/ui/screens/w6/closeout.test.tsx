import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import type { Review } from "@/lib/api/v2/ledger";
import type { KeyMapping } from "@/lib/api/v2/compare";
import { RebuildSheet } from "@/ui/screens/admin/RebuildSheet";
import { DecisionReviewSheet } from "@/ui/screens/work/DecisionReviewSheet";
import { StoredData } from "@/ui/screens/runs/StoredData";
import { KeyMappingBlock } from "@/ui/screens/load/KeyMappingBlock";
import { whyWords } from "@/ui/screens/load/keyText";
import { SummaryTab } from "@/ui/screens/load/KeyForecastTabs";
import { run as keyRun } from "@/ui/screens/load/keyTestData";
import { ExtractSettingsCard } from "@/ui/screens/object-tabs/ExtractSettingsCard";

const m = vi.hoisted(() => ({ rebuild: vi.fn(), rebuilds: vi.fn(), trail: vi.fn(), manifest: vi.fn(), guard: vi.fn(), forecast: vi.fn(), get: vi.fn(), put: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/reports", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/reports")>()), rebuildReportFile: m.rebuild, getReportRebuilds: m.rebuilds }));
vi.mock("@/lib/api/v2/ledger", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/ledger")>()), getLedgerTrail: m.trail }));
vi.mock("@/lib/api/v2/replay", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/replay")>()), getSnapshotManifest: m.manifest, getSourceGuardRuns: m.guard }));
vi.mock("@/lib/api/v2/key-forecast", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/key-forecast")>()), getForecastRun: m.forecast }));
vi.mock("@/lib/api/v2/attributes", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/attributes")>()), getExtractSettings: m.get, putExtractSettings: m.put }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); m.rebuilds.mockResolvedValue({ items: [] }); m.trail.mockResolvedValue({ items: [] }); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const shell = (ui: React.ReactElement) => <AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></ToastHost></AletheiaProvider>;
const mount = (ui: React.ReactElement) => renderWithQuery(shell(ui));

const arg = { id: "rf-1", name: "board-2026-10-16.pdf", versionId: "v-1", runLabel: "Run of 16 Oct 2026" };
const out = (o: Record<string, unknown> = {}) => ({
  id: "rb-1", file_id: "rf-1", replay_id: null, status: "match", original_sha256: "a".repeat(64), sha256: "a".repeat(64), inputs_changed: [], findings_match: true,
  guarantee: { byte_exact: true, reasons: [] }, error: null, duration_s: 0.4, requested_by_label: "Demo user", created_at: "2026-12-20T10:00:00Z", ...o,
});

describe("Rebuild sheet", () => {
  it("says a match is identical byte for byte and shows both digests", async () => {
    m.rebuild.mockResolvedValue(out());
    mount(<RebuildSheet arg={arg} />);
    expect(await screen.findByText("This file was rebuilt from run Run of 16 Oct 2026 and is identical, byte for byte.")).toBeTruthy();
    expect(screen.getAllByText("aaaaaaaaaaaa").length).toBe(2);
    expect(screen.getByText("Every link of the chain holds: the run, its findings, the data behind the report and the file.")).toBeTruthy();
    expect(m.rebuild).toHaveBeenCalledTimes(1);
  });

  it("names the changed data and puts each reason that stops the guarantee in words", async () => {
    m.rebuild.mockResolvedValue(out({ status: "inputs_changed", inputs_changed: ["tenant_name", "scoring"], sha256: "b".repeat(64), findings_match: null, guarantee: { byte_exact: false, reasons: ["no_replay", "inputs_changed", "file_differs"] } }));
    m.rebuilds.mockResolvedValue({ items: [out({ id: "rb-0", status: "match" })] });
    mount(<RebuildSheet arg={arg} />);
    expect(await screen.findByText("The data behind this report has changed since it was made: tenant_name, scoring. The file was not expected to match.")).toBeTruthy();
    expect(screen.getByText("This run has not been replayed, so its findings are not proven.")).toBeTruthy();
    expect(screen.getByText("The data behind this report has changed.")).toBeTruthy();
    expect(screen.getByText("The rebuilt file differs from the stored file.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Replay this run" })).toBeTruthy();
    expect(await screen.findByText("Demo user")).toBeTruthy();
  });

  it("explains a refusal in words", async () => {
    m.rebuild.mockRejectedValue({ response: { status: 409, data: { detail: "not_rebuildable", reason: "stored_before_wave_6" } } });
    mount(<RebuildSheet arg={arg} />);
    expect(await screen.findByText("This file cannot be rebuilt")).toBeTruthy();
    expect(screen.getByText("This file was stored before rebuilding was possible.")).toBeTruthy();
  });
});

const review = (o: Partial<Review> = {}): Review => ({
  id: "E1", kind: "source_edit", status: "open", module: "material_master", check_id: "MM-GRP-002", rule_message: "Material group is blank", grain: "MARA", record_key: "MATNR=100207",
  decision: "reject", decided_at: "2026-12-01T10:00:00Z", decided_by: "Demo steward", before_values: null, after_values: null, changed_fields: ["MARA.MATKL", "MARA.MEINS"], judged_field_changed: true,
  timing: "after_decision", match: "record", changed_by: "SAPUSER42", changed_tcode: "MM02", changed_at: "2026-12-03T10:00:00Z", change_count: 2, version_id: "v-1", issue_id: null, created_at: "2026-12-04T10:00:00Z", ...o,
});

describe("Source edit review card", () => {
  it("lists the fields changed and says the judged field was changed", () => {
    mount(<DecisionReviewSheet review={review()} />);
    expect(screen.getByText("Fields changed: MARA.MATKL, MARA.MEINS")).toBeTruthy();
    expect(screen.getByText("The field this decision judged was changed.")).toBeTruthy();
  });
  it("says the judged field was not changed when it was not", () => {
    mount(<DecisionReviewSheet review={review({ judged_field_changed: false })} />);
    expect(screen.getByText("The judged field was not changed.")).toBeTruthy();
  });
  it("says nothing about the judged field when there is no field detail", () => {
    mount(<DecisionReviewSheet review={review({ judged_field_changed: null, changed_fields: [] })} />);
    expect(screen.queryByText(/judged/i)).toBeNull();
    expect(screen.queryByText(/Fields changed/)).toBeNull();
  });
  it("shows the field detail of the guard run and the reviews it opened for the judged field", async () => {
    m.manifest.mockResolvedValue({ version_id: "v1", manifest_sha256: "abcdef012345" + "0".repeat(52), sealed_at: "2026-12-20T10:00:00Z", sealed_by: null, extraction_mode: "delta", system_id: null, baseline_version_id: null, table_count: 1, row_count: 1, bytes: 1, purged: false, objects: [], events: [], pending_tombstones: [], last_verified: null });
    m.guard.mockResolvedValue({ items: [{ version_id: "v1", baseline_version_id: null, status: "done", decisions_checked: 5, flagged: 2, flagged_named: 1, tables_compared: 3, tables_not_compared: [], changedocs: true, field_detail: "partial", flagged_judged: 1, created_at: "x" }] });
    mount(<StoredData versionId="v1" />);
    expect(await screen.findByText(/Field detail: partial/)).toBeTruthy();
    expect(screen.getByText(/1 review opened because the judged field was changed/)).toBeTruthy();
  });
});

const km = (o: Partial<KeyMapping> = {}): KeyMapping => ({ scenario_id: "ks-1", agreed_at: "2026-12-01T10:00:00Z", objects: { MATNR: { mapped: 1240, applied: true, reason: null }, KUNNR: { mapped: 0, applied: false, reason: "too_large" }, LIFNR: { mapped: 0, applied: false, reason: "no_file" } }, not_in_mapping: 0, ...o });

describe("Key mapping block", () => {
  it("counts the keys translated and says why an object was not applied", () => {
    render(<KeyMappingBlock km={km()} />);
    expect(screen.getByText("1,240 keys translated by the agreed mapping")).toBeTruthy();
    expect(screen.getByText("The agreed mapping changes too many keys to apply here.")).toBeTruthy();
    expect(screen.getByText("The agreed mapping file is missing, so it was not applied.")).toBeTruthy();
    expect(screen.queryByText(/older than this data/)).toBeNull();
    expect(screen.queryByText(/waiting for numbers/)).toBeNull();
  });
  it("says the mapping is older than the data and counts records awaiting numbers", () => {
    render(<KeyMappingBlock km={km({ not_in_mapping: 12, objects: { MATNR: { mapped: 5, applied: true, reason: null, awaiting_numbers: 340 } } })} />);
    expect(screen.getByText(/The agreed mapping is older than this data. Run the forecast again./)).toBeTruthy();
    expect(screen.getByText("340 records are waiting for numbers from the target and are not mapped yet.")).toBeTruthy();
  });
  it("renders nothing when no mapping is agreed", () => {
    const a = render(<KeyMappingBlock km={undefined} />);
    expect(a.container.innerHTML).toBe("");
    const b = render(<KeyMappingBlock km={km({ objects: {} })} />);
    expect(b.container.innerHTML).toBe("");
  });
});

describe("Fuzzy score", () => {
  it("words the evidence with the score", () => {
    expect(whyWords({ evidence: "fuzzy_score", score: 0.93, fields_compared: null, fields_equal: null })).toBe("Match score 0.93");
    expect(whyWords({ evidence: "fuzzy_score", score: null, fields_compared: null, fields_equal: null })).toBe("Matched by score");
  });
  it("shows the two coverage counts when present", async () => {
    m.forecast.mockResolvedValue(keyRun({ coverage: { tables_missing: [], ranges_unresolved: [], identity_fields_missing: [], nriv_not_read: [], fuzzy_not_scored: 4, fuzzy_unavailable: 2 } }));
    mount(<SummaryTab runId="kr-1" onRun={() => undefined} />);
    expect(await screen.findByText(/4 clashing numbers were not scored for a likely match/)).toBeTruthy();
    expect(screen.getByText(/2 clashing numbers could not be scored/)).toBeTruthy();
  });
});

describe("Extract settings", () => {
  const settings = { text_languages: ["E"], class_types: ["001"], defaults: { text_languages: ["E"], class_types: ["001"] } };
  it("shows both values and the sentence, and saves a change", async () => {
    m.get.mockResolvedValue(settings);
    m.put.mockResolvedValue({ ...settings, text_languages: ["E", "D"] });
    mount(<ExtractSettingsCard />);
    expect(await screen.findByText("Takes effect at the next extraction.")).toBeTruthy();
    expect(screen.getByText("E")).toBeTruthy();
    expect(screen.getByText("001")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText(/Text languages/), { target: { value: "E, D" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(m.put).toHaveBeenCalledWith({ text_languages: ["E", "D"], class_types: ["001"] }));
    expect(await screen.findByText("Sources saved")).toBeTruthy();
  });
  it("shows the server's message when a value is refused", async () => {
    m.get.mockResolvedValue(settings);
    m.put.mockRejectedValue({ response: { status: 422, data: { detail: "ENG is not a valid language" } } });
    mount(<ExtractSettingsCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText(/Text languages/), { target: { value: "ENG" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("ENG is not a valid language")).toBeTruthy();
  });
});
