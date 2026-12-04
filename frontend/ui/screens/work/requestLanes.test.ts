import { describe, expect, it, vi } from "vitest";
import type { RequestSummary } from "@/lib/api/v2/data-requests";
import { requestLanes } from "./requestLanes";

const req = (id: string, status: RequestSummary["status"], open: number, rejected = 0): RequestSummary => ({
  id, version_id: "v1", module: "material_master", owner_id: "u-1", owner_name: "Lerato", due_date: "2026-12-10", note: `Request ${id}`, created_at: "2026-12-01",
  total: 10, open, submitted: 10 - open - rejected, approved: status === "approved" ? 10 : 0, rejected, status,
});

describe("requestLanes", () => {
  it("sorts requests into open, submitted and approved", () => {
    const lanes = requestLanes([req("a", "approved", 0), req("b", "open", 4), req("c", "submitted", 0), req("d", "open", 2, 1)], null, () => undefined);
    expect(lanes.map((l) => l.id)).toEqual(["open", "submitted", "approved"]);
    expect(lanes.map((l) => l.cards.map((c) => c.id))).toEqual([["b", "d"], ["c"], ["a"]]);
  });
  it("shows the object with its text, flags rejected answers and picks a request", () => {
    const pick = vi.fn();
    const [open] = requestLanes([req("b", "open", 4), req("d", "open", 2, 1)], "d", pick);
    expect(open.cards[0].code).toMatchObject({ code: "material_master" });
    expect(open.cards[0].code?.description).toBeTruthy();
    expect(open.cards[0].value).toMatchObject({ text: "4 / 10", band: "warning" });
    expect(open.cards[1].value?.band).toBe("critical");
    expect(open.cards[1].badge?.label).toBe("1 rejected");
    expect(open.cards[1].selected).toBe(true);
    open.cards[0].onSelect?.();
    expect(pick).toHaveBeenCalledWith("b");
  });
});
