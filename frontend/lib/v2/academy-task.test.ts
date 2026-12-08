import { describe, expect, it } from "vitest";
import { routeEvidence, shouldCheck, type ActiveTask } from "./academy-task";

const task = (kind: ActiveTask["kind"]): ActiveTask => ({ moduleKey: "mer-101-04", course: "MER-101", title: "t", kind, instruction: "i" });

describe("academy task watcher", () => {
  it("counts a route task only outside the Learning screens", () => {
    expect(shouldCheck(task("route"), "/o/ecc/material_master")).toBe(true);
    expect(shouldCheck(task("route"), "/learn/mer-101/mer-101-04")).toBe(false);
    expect(shouldCheck(task("attest"), "/work")).toBe(false);
    expect(shouldCheck(null, "/work")).toBe(false);
  });
  it("evidence drops learn and fixture params and stamps the time", () => {
    const at = new Date("2026-12-09T08:00:00Z");
    const e = routeEvidence("/work", new URLSearchParams("learn=1&fixture=1&tab=open"), at);
    expect(e).toEqual({ path: "/work", query: { tab: "open" }, at: at.toISOString() });
  });
});
