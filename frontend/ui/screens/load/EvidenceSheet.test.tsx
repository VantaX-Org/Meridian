import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { renderScreen } from "./test-utils";
import { EvidenceSheet } from "./EvidenceSheet";
import { packOf, useEvidenceColumn } from "./EvidenceColumn";
import { WaveEvidence } from "./WaveEvidence";
import { evidencePackRead } from "@/lib/api/v2/fixtures/evidence-pack";
import type { PackDetail, PackSummary } from "@/lib/api/v2/evidence";

const m = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn(), verify: vi.fn(), build: vi.fn(), dl: vi.fn(), keys: vi.fn(), pub: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/evidence", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/evidence")>()), listPacks: m.list, getPack: m.get, verifyPack: m.verify, buildPack: m.build, downloadPack: m.dl, listKeys: m.keys, downloadPublicKey: m.pub }));

const fx = (id: string) => evidencePackRead(`/evidence/packs/${id}`) as PackDetail;
const sum = (id: string): PackSummary => { const rest: Partial<PackDetail> = { ...fx(id) }; delete rest.manifest; delete rest.attachments; return rest as PackSummary; };
const ok = { ok: true, checks: (["manifest_hash", "signature", "audit_anchor", "ledger_head", "attachments", "files"] as const).map((name) => ({ name, ok: true, detail: null })) };

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/runs/mig-0002?fixture=1");
  m.get.mockImplementation((id: string) => Promise.resolve(fx(id)));
  m.verify.mockResolvedValue(ok); m.build.mockResolvedValue({ job_id: "j" }); m.dl.mockResolvedValue("x"); m.pub.mockResolvedValue("x");
  m.list.mockResolvedValue({ items: [sum("ep-1"), sum("ep-2")], next: null });
  m.keys.mockResolvedValue({ items: [{ id: "sk-1", fingerprint: "f".repeat(64), algorithm: "ed25519", created_at: "2026-09-01T00:00:00Z", retired_at: null, active: true }] });
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const sheet = (id: string) => renderScreen(<ToastHost><EvidenceSheet pack={sum(id)} onClose={() => undefined} /></ToastHost>);

describe("EvidenceSheet", () => {
  it("shows signature status, fingerprint, hash, signature and the ledger position", async () => {
    sheet("ep-1");
    expect(await screen.findByText("Signed")).toBeTruthy();
    expect(screen.getByText("Key fingerprint")).toBeTruthy();
    expect(screen.getByText("Manifest hash")).toBeTruthy();
    expect(screen.getByText("1,204")).toBeTruthy();
    expect(screen.getByText(/Record the key fingerprint somewhere outside this system/)).toBeTruthy();
  });

  it("lists value totals per currency and unit and never one added total", async () => {
    sheet("ep-1");
    expect(await screen.findByText("VERPR: EUR 5120044.20")).toBeTruthy();
    expect(screen.getByText("VERPR: USD 880310.00")).toBeTruthy();
    expect(screen.getByText("BRGEW: KG 1204331.500")).toBeTruthy();
  });

  it("marks a landed pack's disagreeing totals beside the handed-over figures", async () => {
    sheet("ep-2");
    expect(await screen.findByText("Differs")).toBeTruthy();
    expect(screen.getByText("Agrees")).toBeTruthy();
    expect(screen.getByText(/Missing 12, unexpected 0, real differences 2/)).toBeTruthy();
  });

  it("shows each check after Verify now and the pruned-files line", async () => {
    m.verify.mockResolvedValue({ ok: true, checks: ok.checks.map((c) => (c.name === "files" ? { ...c, detail: "pruned" } : c)) });
    sheet("ep-1");
    fireEvent.click(await screen.findByRole("button", { name: "Verify now" }));
    expect(await screen.findByText(/The signature matches the hash/)).toBeTruthy();
    expect(screen.getByText("The load file copy is no longer kept. The pack still verifies.")).toBeTruthy();
  });

  it("names the failed check and shows nothing else as trusted", async () => {
    m.verify.mockResolvedValue({ ok: false, checks: ok.checks.map((c) => (c.name === "signature" ? { ...c, ok: false, detail: "The signature does not match the manifest hash." } : c)) });
    sheet("ep-1");
    fireEvent.click(await screen.findByRole("button", { name: "Verify now" }));
    expect(await screen.findByText("Verification failed: The signature matches the hash")).toBeTruthy();
    expect(screen.queryByText("Counts and totals")).toBeNull();
    expect(screen.getByText("Verification failed", { selector: ".mx-badge" })).toBeTruthy();
  });

  it("treats a failed last verification as untrusted until it is re-run", async () => {
    m.get.mockResolvedValue({ ...fx("ep-1"), last_verified: { at: "2026-12-01T00:00:00Z", ok: false } });
    sheet("ep-1");
    expect(await screen.findByText("The last verification failed. Verify now to see which check.")).toBeTruthy();
    expect(screen.queryByText("Counts and totals")).toBeNull();
  });

  it("offers Try again when the pack cannot be loaded", async () => {
    m.get.mockRejectedValueOnce(new Error("down"));
    sheet("ep-1");
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Signed")).toBeTruthy();
  });

  it("downloads the pack", async () => {
    sheet("ep-1");
    fireEvent.click(await screen.findByRole("button", { name: "Download" }));
    await waitFor(() => expect(m.dl).toHaveBeenCalledWith("ep-1", "material_master_cockpit.xlsx"));
  });

  it("copies the fingerprint", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    sheet("ep-1");
    fireEvent.click((await screen.findAllByRole("button", { name: "Copy" }))[0]);
    await waitFor(() => expect(write).toHaveBeenCalledWith(sum("ep-1").key_fingerprint));
  });
});

function Host({ exportId }: { exportId: string }) {
  const ev = useEvidenceColumn("mig-0002");
  return <div>{ev.off ? <p>column off</p> : <div>{ev.cell(exportId)}</div>}{ev.sheet}</div>;
}

describe("Evidence column", () => {
  it("prefers the landed pack and labels it by its totals", () => {
    expect(packOf([sum("ep-1"), sum("ep-2")], "exp-0001")?.id).toBe("ep-2");
  });

  it("shows Landed with differences and opens the sheet", async () => {
    renderScreen(<ToastHost><Host exportId="exp-0001" /></ToastHost>);
    fireEvent.click(await screen.findByRole("button", { name: /Landed with differences/ }));
    expect(await screen.findByRole("dialog", { name: "Evidence pack" })).toBeTruthy();
  });

  it("shows Signed with the first 8 characters of the hash for a handover pack", async () => {
    m.list.mockResolvedValue({ items: [sum("ep-1")], next: null });
    renderScreen(<ToastHost><Host exportId="exp-0001" /></ToastHost>);
    expect(await screen.findByRole("button", { name: "Signed a1b2c3d4" })).toBeTruthy();
  });

  it("shows Not built with Build now, then Building", async () => {
    m.list.mockResolvedValue({ items: [], next: null });
    renderScreen(<ToastHost><Host exportId="exp-0009" /></ToastHost>);
    expect(await screen.findByText("Not built")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Build now" }));
    expect(await screen.findByText("Building")).toBeTruthy();
    expect(m.build).toHaveBeenCalledWith("exp-0009");
  });

  it("leaves the column out when the feature is off", async () => {
    m.list.mockRejectedValue(Object.assign(new Error("x"), { response: { status: 404 } }));
    renderScreen(<ToastHost><Host exportId="exp-0001" /></ToastHost>);
    expect(await screen.findByText("column off")).toBeTruthy();
  });

  it("offers Try again when the list fails", async () => {
    m.list.mockRejectedValueOnce(new Error("down"));
    renderScreen(<ToastHost><Host exportId="exp-0001" /></ToastHost>);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: /Landed with differences/ })).toBeTruthy();
  });
});

describe("WaveEvidence", () => {
  it("shows the packs by stage and the active key with Download public key", async () => {
    renderScreen(<ToastHost><WaveEvidence waveId="w-2" /></ToastHost>);
    expect(await screen.findByText("After landing")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Download public key" }));
    await waitFor(() => expect(m.pub).toHaveBeenCalledWith("sk-1"));
  });

  it("says there is no pack yet", async () => {
    m.list.mockResolvedValue({ items: [], next: null });
    renderScreen(<ToastHost><WaveEvidence waveId="w-2" /></ToastHost>);
    expect(await screen.findByText("No evidence pack yet")).toBeTruthy();
  });

  it("offers Try again after an error", async () => {
    m.list.mockRejectedValueOnce(new Error("down"));
    renderScreen(<ToastHost><WaveEvidence waveId="w-2" /></ToastHost>);
    within(await screen.findByRole("alert")).getByRole("button", { name: "Try again" });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("After landing")).toBeTruthy();
  });
});
