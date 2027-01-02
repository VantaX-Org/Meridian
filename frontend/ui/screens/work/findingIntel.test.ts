import { describe, expect, it } from "vitest";
import { intel } from "@/lib/api/v2/fixtures/findings";
import { intelRows, moveCheckId, noFixText } from "./findingIntel";

const mt = ((_id: string | null | undefined, english: string) => english) as Parameters<typeof intelRows>[1];

describe("finding intelligence in words", () => {
  it("reads a rule finding: origin with its interval, blocked features, the learned load failure and the verified draft", () => {
    const rows = intelRows(intel("v1", "MM-001"), mt);
    expect(rows.map((r) => r.label)).toEqual(["Root cause", "Impact", "Predicted load", "Fix draft"]);
    expect(rows[0].value).toContain("82.5% were last set by an interface or batch user via BAPI_MATERIAL_SAVEDATA.");
    expect(rows[0].value).toContain("95% interval 79.1 to 85.4%");
    expect(rows[0].value).toContain("3 records were changed in SAP after a decision on it.");
    expect(rows[1].value).toContain("Blocks Procurement (ME21N, ME51N)");
    expect(rows[1].value).toContain("1 wave gate opens.");
    expect(rows[2].value).toContain("412 of 1,840 failing records are predicted to fail the load.");
    expect(rows[2].value).toContain("SAP message M3 305, learned from past load logs.");
    expect(rows[3].value).toContain("Snap to the check table");
    expect(rows[3].value).toContain("values from T134.MTART");
    expect(rows.some((r) => r.unknown)).toBe(false);
  });
  it("reads a move finding: structural cause, no shadow load yet marked unknown, the registry instruction waiting", () => {
    const id = moveCheckId("check.material.view_without_material", "view_without_material", "material_plant");
    expect(id).toBe("move:material:view_without_material:material_plant");
    const rows = intelRows(intel("v1", id), mt);
    expect(rows[0].value).toBe("a plant view of a material with no basic data");
    expect(rows[1].value).toContain("It blocks the load;");
    expect(rows[2]).toMatchObject({ value: "No shadow load yet.", unknown: true });
    expect(rows[3].value).toBe("Waiting for a second person. Load the material's basic data first, or drop the plant view.");
  });
  it("says why there is no fix, never a guess", () => {
    expect(noFixText("blank_needs_person")).toBe("No machine fix: a blank value must come from a person.");
    expect(noFixText("something_new")).toBe("No machine fix: this needs a person's judgement.");
  });
});
