import { describe, expect, it } from "vitest";
import type { Job } from "@/types/jobs";
import { openFailures, plainFailure, stripFailure, STRIP_WINDOW_SECONDS } from "./jobs";

const job = (id: string, status: Job["status"], started_at: number, finished_at: number | null): Job =>
  ({ id, kind: "extraction", status, label: "", modules: [], started_at, finished_at, system_id: "s1" }) as unknown as Job;

describe("openFailures", () => {
  it("keeps a failure nothing has replaced", () => {
    expect(openFailures([job("f", "failed", 100, 200)]).map((j) => j.id)).toEqual(["f"]);
  });
  it("drops a failure a later retry is still running for", () => {
    expect(openFailures([job("f", "failed", 100, 200), job("r", "running", 300, null)])).toEqual([]);
  });
  it("drops a failure a later queued retry will redo", () => {
    expect(openFailures([job("f", "failed", 100, 200), job("q", "queued", 300, null)])).toEqual([]);
  });
  it("keeps a failure when the running job started before it", () => {
    expect(openFailures([job("f", "failed", 100, 200), job("r", "running", 50, null)]).map((j) => j.id)).toEqual(["f"]);
  });
  it("drops a failure a later success replaced", () => {
    expect(openFailures([job("f", "failed", 100, 200), job("c", "completed", 250, 400)])).toEqual([]);
  });
  it("keeps only the newest failure per system, so a dismiss does not surface an older one", () => {
    expect(openFailures([job("old", "failed", 100, 200), job("new", "failed", 300, 400)]).map((j) => j.id)).toEqual(["new"]);
  });
  it("drops a failure a later cancel closed", () => {
    expect(openFailures([job("f", "failed", 100, 200), job("x", "cancelled", 300, 350)])).toEqual([]);
  });
});

describe("stripFailure", () => {
  const now = 1_000_000;
  it("shows a failure from the last 24 hours", () => {
    expect(stripFailure([job("f", "failed", now - 600, now - 300)], [], now)?.id).toBe("f");
  });
  it("leaves an older failure to the jobs list and the inbox", () => {
    expect(stripFailure([job("f", "failed", now - STRIP_WINDOW_SECONDS - 600, now - STRIP_WINDOW_SECONDS - 1)], [], now)).toBeUndefined();
  });
  it("hides a failure this person dismissed", () => {
    expect(stripFailure([job("f", "failed", now - 600, now - 300)], ["f"], now)).toBeUndefined();
  });
});

describe("plainFailure", () => {
  it("says a refused sign-in in plain words, without the HTTP code", () => {
    const s = plainFailure("OData refused credentials (HTTP 401). Check the client id and secret.");
    expect(s).toMatch(/refused the sign-in/);
    expect(s).not.toMatch(/HTTP|401/);
  });
  it("says a missing authorisation in plain words", () => {
    expect(plainFailure("HTTP 403 Forbidden")).toMatch(/no authorisation/);
  });
  it("strips a raw HTTP code from any other reason", () => {
    expect(plainFailure("The table MARA could not be read (HTTP 500). Retry later.")).toBe("The table MARA could not be read.");
  });
});
