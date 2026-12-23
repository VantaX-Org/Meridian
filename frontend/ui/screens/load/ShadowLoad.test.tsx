import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { renderScreen } from "./test-utils";
import { ShadowLoad } from "./ShadowLoad";
import type { LearnedRule, Match, Shadow, ShadowGroup } from "@/lib/api/v2/shadow-load";

const m = vi.hoisted(() => ({ shadow: vi.fn(), groups: vi.fn(), records: vi.fn(), logs: vi.fn(), learned: vi.fn(), dismiss: vi.fn(), compare: vi.fn(), preview: vi.fn(), upload: vi.fn(), del: vi.fn(), events: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/shadow-load", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/shadow-load")>()),
  getShadow: m.shadow, getShadowGroups: m.groups, getShadowRecords: m.records, listLoadLogs: m.logs, getLearnedRules: m.learned, dismissLearnedRule: m.dismiss,
  compareShadow: m.compare, previewLoadLog: m.preview, uploadLoadLog: m.upload, deleteLoadLog: m.del,
}));
vi.mock("@/lib/api/v2/migration", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/migration")>()), getLoadEvents: m.events }));

const shadow = (o: Partial<Shadow> = {}): Shadow => ({ run_id: "r1", config_basis: "live", records: 1000, predicted_fail: 30, predicted_provisional: 5, not_evaluated: [], match: null, created_at: "2026-12-01T00:00:00Z", ...o });
const group = (o: Partial<ShadowGroup> = {}): ShadowGroup => ({ module: "material_master", predictor: "SL-CT", family: "check_table", words: "Base unit is not in the target", target_table: "MARA", target_field: "MEINS", field_text: "Base Unit of Measure", org_unit: null, severity: "critical", basis: "live", provisional: false, records: 12, expected_message: null, measured_precision: null, samples: [], ...o });
const match = (o: Partial<Match> = {}): Match => ({ id: "m1", stage: "mock1", scope_records: 900, tp: 20, fp: 5, fn: 10, tn: 865, match_rate: 0.983, precision: 0.8, recall: 0.667, successes: "measured", by_predictor: [], by_message: [], unpredicted: [], unresolved_keys: { count: 0, first: [] }, held_back_predicted: 0, learned: { message_maps: 2, rules_added: 1, rules_withdrawn: 0 }, created_at: "2026-12-02T00:00:00Z", ...o });
const rule = (o: Partial<LearnedRule> = {}): LearnedRule => ({ id: "lr1", target_table: "MARC", target_field: "WERKS", field_text: "Plant", value: "2100", msg_class: "M3", msg_no: "305", msg_text: "Plant is not maintained", support: 90, contradicted: 0, status: "active", updated_at: "2026-12-02T00:00:00Z", ...o });

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/runs/r1?fixture=1");
  m.shadow.mockResolvedValue(shadow());
  m.groups.mockResolvedValue({ items: [group()] });
  m.records.mockResolvedValue({ items: [{ record_key: "10007001", source_table: "MARA", target_table: "MARA", target_field: "MEINS", org_unit: null, severity: "critical", basis: "live" }], next: null });
  m.logs.mockResolvedValue({ items: [] });
  m.learned.mockResolvedValue({ items: [] });
  m.events.mockResolvedValue({ items: [{ id: "e1", run_id: "r1", filename: "load.xlsx" }] });
  m.dismiss.mockResolvedValue(rule({ status: "dismissed" }));
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderScreen(<ToastHost><ShadowLoad runId="r1" /></ToastHost>);

describe("ShadowLoad", () => {
  it("shows a skeleton while loading", () => {
    m.shadow.mockReturnValue(new Promise(() => undefined));
    mount();
    expect(screen.getByRole("status", { name: "Loading the load prediction" })).toBeTruthy();
  });

  it("offers Try again after an error", async () => {
    m.shadow.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Records judged")).toBeTruthy();
  });

  it("says a run made before the prediction has none", async () => {
    m.shadow.mockResolvedValue(null);
    mount();
    expect(await screen.findByText("This run has no load prediction. Run the analysis again to get one.")).toBeTruthy();
  });

  it("shows the four tiles and the predicted errors, with Not learned yet for an unknown message", async () => {
    mount();
    expect(await screen.findByText("Records judged")).toBeTruthy();
    expect(screen.getByText("Not compared yet")).toBeTruthy();
    expect(await screen.findByText("Base unit is not in the target")).toBeTruthy();
    expect(screen.getByText("Not learned yet")).toBeTruthy();
    expect(screen.getAllByText("Live configuration").length).toBeGreaterThan(1);
  });

  it("shows a learned message class and number in mono beside its text", async () => {
    m.groups.mockResolvedValue({ items: [group({ expected_message: { class: "M3", number: "021", text: "Unit is not defined", support: 0.9 }, measured_precision: 0.94 })] });
    mount();
    expect(await screen.findByText("M3 021")).toBeTruthy();
    expect(screen.getByText(/Unit is not defined/)).toBeTruthy();
    expect(screen.getByText("94%")).toBeTruthy();
  });

  it("explains an empty list with the count judged and the basis", async () => {
    m.groups.mockResolvedValue({ items: [] });
    mount();
    expect(await screen.findByText("No record is predicted to fail.")).toBeTruthy();
    expect(screen.getByText(/1,000 records were judged on the live configuration/)).toBeTruthy();
  });

  it("warns that a baseline-only prediction is provisional", async () => {
    m.shadow.mockResolvedValue(shadow({ config_basis: "baseline" }));
    mount();
    expect(await screen.findByText("The target system is not connected. These predictions use the SAP standard and are provisional.")).toBeTruthy();
  });

  it("lists what could not be evaluated", async () => {
    m.shadow.mockResolvedValue(shadow({ not_evaluated: [{ predictor: "SL-NR", reason: "table_not_read", table: "NRIV" }] }));
    mount();
    expect(await screen.findByText("Show what could not be checked")).toBeTruthy();
    expect(screen.getByText(/Connect the target system and sync its configuration/)).toBeTruthy();
  });

  it("opens the records of a cause in a sheet", async () => {
    mount();
    fireEvent.click(await screen.findByText("Base unit is not in the target"));
    const sheet = await screen.findByRole("dialog", { name: "Records predicted to fail" });
    expect(await within(sheet).findByText("10007001")).toBeTruthy();
  });

  it("shows the upload action and what a log needs when nothing was compared", async () => {
    mount();
    expect(await screen.findByText("No load log yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Upload a load log" })).toBeTruthy();
  });

  it("shows the comparison, with the inferred label when no reconciliation exists", async () => {
    m.shadow.mockResolvedValue(shadow({ match: match({ successes: "inferred" }) }));
    mount();
    expect(await screen.findByText("Successes are inferred from the error log. Reconcile against the target for a measured rate.")).toBeTruthy();
    expect(screen.getByRole("table", { name: "Predicted against actual" })).toBeTruthy();
    expect(screen.getByText("Inferred from the error log")).toBeTruthy();
  });

  it("does not show the inferred label for a measured comparison", async () => {
    m.shadow.mockResolvedValue(shadow({ match: match() }));
    mount();
    expect(await screen.findByText("Measured against the target")).toBeTruthy();
    expect(screen.queryByText(/Successes are inferred/)).toBeNull();
  });

  it("names unresolved keys and sends the reader to the mapping", async () => {
    m.shadow.mockResolvedValue(shadow({ match: match({ unresolved_keys: { count: 3, first: ["A1", "A2"] } }) }));
    mount();
    expect(await screen.findByText(/3 keys in the log did not match a record: A1, A2\. Check the key columns in the mapping\./)).toBeTruthy();
  });

  it("groups unpredicted failures by message with sample records", async () => {
    m.shadow.mockResolvedValue(shadow({ match: match({ unpredicted: [{ msg_class: "M3", msg_no: "305", msg_text: "Plant is not maintained", records: 90, samples: ["S1"] }] }) }));
    mount();
    expect(await screen.findByText("M3 305")).toBeTruthy();
    expect(screen.getByText("S1")).toBeTruthy();
  });

  it("shows what was learned and dismisses a rule for a person who may manage rules", async () => {
    m.shadow.mockResolvedValue(shadow({ match: match() }));
    m.learned.mockResolvedValue({ items: [rule(), rule({ id: "lr2", value: null, msg_class: null, msg_no: null })] });
    mount();
    expect(await screen.findByText("Personal value, not shown")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Dismiss" })[0]);
    await waitFor(() => expect(m.dismiss).toHaveBeenCalled());
  });

  it("disables Dismiss when the role may not manage rules", async () => {
    window.history.replaceState(null, "", "/load/runs/r1?fixture=1&role=viewer");
    m.shadow.mockResolvedValue(shadow({ match: match() }));
    m.learned.mockResolvedValue({ items: [rule()] });
    mount();
    const b = await screen.findByRole("button", { name: "Dismiss" });
    expect((b as HTMLButtonElement).disabled).toBe(true);
    expect(b.getAttribute("title")).toBe("Your role cannot manage rules.");
  });

  it("uploads a log through preview and mapping", async () => {
    m.preview.mockResolvedValue({ headers: ["Material", "Type", "Message"], sample_rows: [["1", "E", "bad"]], suggested_map: { key: ["Material"], msg_type: "Type", msg_text: "Message" }, remembered: true });
    m.upload.mockResolvedValue({ id: "ll1", job_id: "j" });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Upload a load log" }));
    const sheet = await screen.findByRole("dialog", { name: "Upload a load log" });
    fireEvent.change(within(sheet).getByLabelText("Load log file"), { target: { files: [new File(["x"], "log.csv", { type: "text/csv" })] } });
    expect(await within(sheet).findByText("The column mapping from the last log with these headers is filled in.")).toBeTruthy();
    fireEvent.change(within(sheet).getByLabelText(/Target table/), { target: { value: "mara" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Upload the log" }));
    await waitFor(() => expect(m.upload).toHaveBeenCalled());
    expect(m.upload.mock.calls[0][2]).toMatchObject({ target_table: "MARA", export_id: "e1" });
  });
});
