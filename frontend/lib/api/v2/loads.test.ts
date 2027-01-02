import { beforeEach, describe, expect, it, vi } from "vitest";

const send = vi.fn();
const get = vi.fn();
vi.mock("./client", () => ({ v2Send: (...a: unknown[]) => send(...a), v2Get: (...a: unknown[]) => get(...a) }));

import { loadAndWait, runDestination } from "./loads";

const RECORDS = { Item: [{ ItemID: "I1" }] };

describe("the load contract client", () => {
  beforeEach(() => { send.mockReset(); get.mockReset(); });

  it("queues the load on the new route family and polls its job to the result", async () => {
    send.mockResolvedValue({ job_id: "j1", status: "queued" });
    get.mockResolvedValueOnce({ job_id: "j1", status: "running" })
      .mockResolvedValueOnce({ job_id: "j1", status: "completed", result: { status: "completed", records: [], records_truncated: false } });
    const out = await loadAndWait<{ status: string }>("run 1", "s4hana_cloud", { records: RECORDS }, 0);
    expect(send).toHaveBeenCalledWith("POST", "/runs/run%201/load/s4hana_cloud/load", { records: RECORDS });
    expect(get).toHaveBeenLastCalledWith("/runs/run%201/load/s4hana_cloud/jobs/j1");
    expect(out).toEqual({ status: "completed", records: [], records_truncated: false, job_id: "j1" });
  });

  it("rejects with the worker's sentence when the send is refused", async () => {
    send.mockResolvedValue({ job_id: "j2", status: "queued" });
    get.mockResolvedValue({ job_id: "j2", status: "refused", error: "The target is a production system.", error_status: 409 });
    await expect(loadAndWait("r", "concur", { records: RECORDS }, 0)).rejects.toMatchObject({
      response: { status: 409, data: { detail: "The target is a production system." } },
    });
  });

  it("queues the staging load by the dry run's sha256 and answers its report, a stopped load included", async () => {
    const sha = "a".repeat(64);
    send.mockResolvedValue({ job_id: "j3", status: "queued" });
    get.mockResolvedValueOnce({ job_id: "j3", status: "running" })
      .mockResolvedValueOnce({ job_id: "j3", status: "stopped", result: { status: "stopped", ok: false, results: [], checks: [] } });
    const out = await loadAndWait<{ status: string; ok: boolean }>("r", "staging", { records_sha256: sha, path: "hana_sql" }, 0);
    expect(send).toHaveBeenCalledWith("POST", "/runs/r/load/staging/load", { records_sha256: sha, path: "hana_sql" });
    expect(get).toHaveBeenLastCalledWith("/runs/r/load/staging/jobs/j3");
    expect(out).toMatchObject({ status: "stopped", ok: false, job_id: "j3" });
  });

  it("answers a sandbox skip without a job", async () => {
    send.mockResolvedValue({ job_id: "", status: "skipped" });
    expect(await loadAndWait("r", "fieldglass", { records: RECORDS }, 0)).toEqual({ status: "skipped", reason: "sandbox" });
    expect(get).not.toHaveBeenCalled();
  });

  it("reads the run's destination from the registry and refuses a run without one", async () => {
    get.mockResolvedValueOnce({ destination: "btp" }).mockResolvedValueOnce({ destination: null });
    expect(await runDestination("r")).toBe("btp");
    await expect(runDestination("r")).rejects.toMatchObject({ response: { status: 422 } });
  });
});
