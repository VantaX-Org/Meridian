import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { CarryStats, Replays } from "./Replays";

const m = vi.hoisted(() => ({ replays: vi.fn(), diff: vi.fn(), carry: vi.fn(), download: vi.fn(), manifest: vi.fn(), post: vi.fn(), head: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/replay", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/replay")>()),
  getReplays: m.replays, getReplayDiff: m.diff, downloadReplayPart: m.download, getSnapshotManifest: m.manifest, postReplay: m.post,
}));
vi.mock("@/lib/api/v2/ledger", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/ledger")>()), getCarryForward: m.carry, getLedgerHead: m.head }));

const replay = (id: string, extra: Record<string, unknown> = {}) => ({
  id, version_id: "v1", kind: "replay", rules: "as_run", status: "done", ledger_seq: 5, modules: [], rule_set: null, engine_version: "1", manifest_sha256: "a".repeat(64),
  result_sha256: "ab12cd34ef56" + "0".repeat(52), findings_sha256: null, records_sha256: null, worklist_sha256: null, counts: null, matches_original: true,
  diff: { findings_new: 0, findings_gone: 0, findings_changed: 0, records_new: 0, records_gone: 0, records_changed: 0 }, guarantee: { byte_exact: true, reasons: [] }, error: null,
  requested_by_label: "Demo steward", created_at: "2026-12-20T10:00:00Z", finished_at: null, ...extra,
});
const notFound = Object.assign(new Error("nf"), { response: { status: 404 } });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></ToastHost></AletheiaProvider>);

describe("Replays", () => {
  it("loads, then says an identical replay is identical and byte for byte, with its digest", async () => {
    m.replays.mockResolvedValue({ items: [replay("r1")] });
    mount(<Replays id="v1" />);
    expect(screen.getByRole("status", { name: "Loading replays" })).toBeTruthy();
    expect(await screen.findByText("Identical to the original run")).toBeTruthy();
    expect(screen.getByText("ab12cd34ef56")).toBeTruthy();
    expect(screen.getByText("Byte for byte")).toBeTruthy();
  });

  it("says when the run has not been replayed", async () => {
    m.replays.mockResolvedValue({ items: [] });
    mount(<Replays id="v1" />);
    expect(await screen.findByText("This run has not been replayed")).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.replays.mockRejectedValueOnce(new Error("down")).mockResolvedValue({ items: [] });
    mount(<Replays id="v1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("This run has not been replayed")).toBeTruthy();
  });

  it("reports a difference, and names the reasons when the result is not comparable", async () => {
    m.replays.mockResolvedValue({ items: [
      replay("r2", { matches_original: false, diff: { findings_new: 3, findings_gone: 1, findings_changed: 0, records_new: 212, records_gone: 40 }, guarantee: { byte_exact: true, reasons: [] } }),
      replay("r3", { matches_original: false, guarantee: { byte_exact: false, reasons: ["current_rules", "erasure_applied"] }, created_at: "2026-12-21T10:00:00Z" }),
    ] });
    mount(<Replays id="v1" />);
    expect(await screen.findByText("Differs from the original run: 3 findings new, 1 gone, 212 records new, 40 gone")).toBeTruthy();
    expect(screen.getByText("Not comparable: today's rules, records erased since")).toBeTruthy();
    expect(screen.getByText("Not byte for byte")).toBeTruthy();
  });

  it("names a changed shared rule file and counts changed records", async () => {
    m.replays.mockResolvedValue({ items: [
      replay("r5", { matches_original: false, diff: { findings_new: 0, findings_gone: 0, findings_changed: 1, records_new: 0, records_gone: 0, records_changed: 4 }, guarantee: { byte_exact: false, reasons: ["engine_version", "shared_files"] } }),
    ] });
    mount(<Replays id="v1" />);
    expect(await screen.findByText("Not comparable: engine build changed, shared rule files changed")).toBeTruthy();
    expect(screen.getByText(/5 changed/)).toBeTruthy();
  });

  it("shows progress state for a replay that is still running", async () => {
    m.replays.mockResolvedValue({ items: [replay("r4", { status: "running", matches_original: null })] });
    mount(<Replays id="v1" />);
    expect(await screen.findByText("Running")).toBeTruthy();
  });

  it("opens the differences with loading, empty and populated states", async () => {
    m.replays.mockResolvedValue({ items: [replay("r2", { matches_original: false })] });
    m.diff.mockResolvedValueOnce({ items: [], next: null }).mockResolvedValue({ items: [{ change: "gone", key: ["material_master", "MM-GRP-002"], original: { module: "material_master", check_id: "MM-GRP-002" }, replay: null }], next: null });
    mount(<Replays id="v1" />);
    fireEvent.click(await screen.findByRole("button", { name: "See differences" }));
    expect(await screen.findByText("No difference here")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Gone" }));
    expect(await screen.findByText("MM-GRP-002")).toBeTruthy();
    expect(m.diff).toHaveBeenLastCalledWith("r2", "findings", "gone");
  });

  it("downloads a part", async () => {
    m.replays.mockResolvedValue({ items: [replay("r1")] });
    m.download.mockResolvedValue("x");
    mount(<Replays id="v1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Download" }));
    fireEvent.click(await screen.findByLabelText("Records file"));
    fireEvent.click(screen.getAllByRole("button", { name: "Export" }).pop()!);
    await waitFor(() => expect(m.download).toHaveBeenCalledWith("r1", "records"));
  });
});

describe("CarryStats", () => {
  const cf = { mode: "on", considered: 10, carried: 7, reapplied: 0, reopened: 2, anchored: 8, unanchored: 1, rule_changed: 0, ledger_seq_at: 4 };
  it("shows the carried, reopened and untied counts, and the mode", async () => {
    m.carry.mockResolvedValue(cf);
    mount(<CarryStats id="v1" />);
    expect(await screen.findByText("Carry-forward is on")).toBeTruthy();
    expect(screen.getByText("Decisions carried")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reopened" })).toBeTruthy();
    expect(screen.getByText("Not tied to values")).toBeTruthy();
  });
  it("labels shadow mode clearly", async () => {
    m.carry.mockResolvedValue({ ...cf, mode: "shadow" });
    mount(<CarryStats id="v1" />);
    expect(await screen.findByText("Shadow: nothing was changed")).toBeTruthy();
    expect(screen.getByText("Would be reopened")).toBeTruthy();
  });
  it("is hidden for a run that predates tracking", async () => {
    m.carry.mockRejectedValue(notFound);
    const { container } = mount(<CarryStats id="v1" />);
    await waitFor(() => expect(m.carry).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(container.querySelector("section")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it("shows loading and error states", async () => {
    m.carry.mockRejectedValueOnce(new Error("down")).mockResolvedValue(cf);
    mount(<CarryStats id="v1" />);
    expect(screen.getByRole("status", { name: "Loading the carried decisions" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Carry-forward is on")).toBeTruthy();
  });
});

describe("Replay this run sheet", () => {
  const open = () => mount(<>{SHEETS["run-replay"].render({ run: "v1" })}</>);
  const man = { version_id: "v1", manifest_sha256: "f".repeat(12) + "0".repeat(52), purged: false, last_verified: { at: "2026-12-20T10:00:00Z", ok: true } };

  it("states the digest and whether the snapshot was verified, then starts the replay", async () => {
    m.manifest.mockResolvedValue(man);
    m.post.mockResolvedValue({ id: "r9", job_id: "j" });
    open();
    expect(screen.getByRole("status", { name: "Loading the stored data" })).toBeTruthy();
    expect(await screen.findByText("ffffffffffff")).toBeTruthy();
    expect(screen.getByText(/verified .*, unchanged/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Start the replay" }));
    await waitFor(() => expect(m.post).toHaveBeenCalledWith({ version_id: "v1", rules: "as_run", ledger_seq: null, modules: null }));
  });

  it("pins the ledger position when decisions as they stand now are chosen, and warns about today's rules", async () => {
    m.manifest.mockResolvedValue(man);
    m.post.mockResolvedValue({ id: "r9", job_id: "j" });
    m.head.mockResolvedValue({ last_seq: 42 });
    open();
    await screen.findByText("ffffffffffff");
    const [rules, decisions] = screen.getAllByRole("combobox");
    fireEvent.change(rules, { target: { value: "current" } });
    fireEvent.change(decisions, { target: { value: "now" } });
    expect(screen.getByText(/cannot be byte for byte/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Start the replay" }));
    await waitFor(() => expect(m.post).toHaveBeenCalledWith({ version_id: "v1", rules: "current", ledger_seq: 42, modules: null }));
  });

  it("says why a purged run or an undigested run cannot be replayed, and retries a failed read", async () => {
    m.manifest.mockResolvedValueOnce({ ...man, purged: true });
    const a = open();
    expect(await screen.findByText("The data of this run was purged, so it cannot be replayed.")).toBeTruthy();
    a.unmount();
    m.manifest.mockRejectedValueOnce(notFound);
    const b = open();
    expect(await screen.findByText(/stored before digests were kept/)).toBeTruthy();
    b.unmount();
    m.manifest.mockRejectedValueOnce(new Error("down")).mockResolvedValue(man);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("ffffffffffff")).toBeTruthy();
  });
});
