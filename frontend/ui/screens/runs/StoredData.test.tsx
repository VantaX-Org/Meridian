import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { StoredData } from "./StoredData";

const m = vi.hoisted(() => ({ manifest: vi.fn(), guard: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/replay", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/replay")>()), getSnapshotManifest: m.manifest, getSourceGuardRuns: m.guard }));

const man = (extra: Record<string, unknown> = {}) => ({
  version_id: "v1", manifest_sha256: "abcdef012345" + "0".repeat(52), sealed_at: "2026-12-20T10:00:00Z", sealed_by: null, extraction_mode: "delta", system_id: null, baseline_version_id: null,
  table_count: 12, row_count: 1000, bytes: 1, purged: false, objects: [], events: [{ event: "erased", table: "KNA1", detail: { tables: 3 }, at: "2026-12-21T10:00:00Z" }], pending_tombstones: [],
  last_verified: { at: "2026-12-22T10:00:00Z", ok: true }, ...extra,
});
const run = (extra: Record<string, unknown> = {}) => ({ version_id: "v1", baseline_version_id: null, status: "done", decisions_checked: 5, flagged: 2, flagged_named: 1, tables_compared: 3, tables_not_compared: ["EKPO"], changedocs: true, created_at: "x", ...extra });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); m.guard.mockResolvedValue({ items: [run()] }); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><StoredData versionId="v1" /></AletheiaProvider>);

describe("StoredData", () => {
  it("loading, then the digest, verification, erasures, source edits and what was not checked", async () => {
    m.manifest.mockResolvedValue(man());
    mount();
    expect(screen.getByRole("status", { name: "Loading the stored data" })).toBeTruthy();
    expect(await screen.findByText("abcdef012345")).toBeTruthy();
    expect(screen.getByText(/Last verified .*: unchanged/)).toBeTruthy();
    expect(screen.getByText(/Records erased on request from 3 tables on/)).toBeTruthy();
    expect(await screen.findByText("2 signed-off records were edited in SAP since their decision")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Review them" }).getAttribute("href")).toContain("/work/queues?review=source_edit");
    expect(screen.getByText("Not checked: EKPO")).toBeTruthy();
  });

  it("names a stored table that no longer matches, in the error tone", async () => {
    m.manifest.mockResolvedValue(man({ last_verified: { at: "2026-12-22T10:00:00Z", ok: false }, extraction_mode: "full" }));
    mount();
    expect(await screen.findByText("A stored table no longer matches its digest")).toBeTruthy();
  });

  it("says when the extraction was stored before digests were kept", async () => {
    m.manifest.mockRejectedValue(Object.assign(new Error("nf"), { response: { status: 404 } }));
    mount();
    expect(await screen.findByText("This extraction was stored before digests were kept")).toBeTruthy();
  });

  it("offers a retry after an error, and reports a clean source check", async () => {
    m.manifest.mockRejectedValueOnce(new Error("down")).mockResolvedValue(man({ events: [] }));
    m.guard.mockResolvedValue({ items: [run({ flagged: 0, tables_not_compared: [] })] });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("No signed-off record was edited in SAP since its decision.")).toBeTruthy();
  });

  it("says when the source check could not be loaded", async () => {
    m.manifest.mockResolvedValue(man());
    m.guard.mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("The source check could not be loaded")).toBeTruthy();
  });
});
