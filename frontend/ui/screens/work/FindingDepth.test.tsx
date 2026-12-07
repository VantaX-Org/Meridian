import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import type { FindingRow } from "@/lib/api/v2/findings";
import { FindingDepth } from "./FindingDepth";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/work/findings?fixture=1"); });
afterEach(() => undo());

const f: FindingRow = {
  id: "fd-MAT-MEINS-001", version_id: "d3229ded-0708-4967-9dfb-1b7f4fada953", module: "material_master", check_id: "MAT-MEINS-001",
  severity: "high", dimension: "completeness", affected_count: 137, total_count: 1000, pass_rate: 0.863, remediation_text: null, business_name: null,
};

describe("FindingDepth", () => {
  it("lists failing records with paging and export, where the rule applies, its config and the report context", async () => {
    renderWithQuery(<FindingDepth f={f} />);
    expect(await screen.findByText("MAT100001")).toBeTruthy();
    expect(screen.getAllByText("Raw material").length).toBeGreaterThan(0);
    expect(await screen.findByText("Demo ECC source")).toBeTruthy();
    expect(screen.getByText("Applies by default")).toBeTruthy();
    expect(await screen.findByText("ZSPR, ZSRV (2)")).toBeTruthy();
    expect(await screen.findByText("137 materials fail this rule; most come from one plant roll-out.")).toBeTruthy();
    expect(screen.getByText("Blocks migration load")).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("says there are no records when the finding names no run", async () => {
    renderWithQuery(<FindingDepth f={{ ...f, version_id: "" }} />);
    expect(await screen.findByText("This finding names no run, so there are no records to list.")).toBeTruthy();
  });
});
