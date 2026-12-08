import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { MobileFinding } from "./MobileFinding";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "ok" as "ok" | "fail" | "slow" | "nogroup" | "nosuggest", calls: 0, setValue: vi.fn(async () => ({ updated: 40 })) }));
const finding = { id: "f1", version_id: "v1", module: "MARA", check_id: "c1", severity: "high", dimension: "completeness", affected_count: 40, total_count: 100, pass_rate: 0.6, remediation_text: "Fill the base unit", business_name: "Base unit missing" };
vi.mock("@/lib/api/v2/findings", async (orig) => ({
  ...(await orig<object>()),
  getFindings: vi.fn(async () => {
    s.calls += 1;
    if (s.mode === "slow") return new Promise(() => undefined);
    if (s.mode === "fail") throw new Error("boom");
    return { total: 1, findings: [finding] };
  }),
}));
vi.mock("@/lib/api/v2/work", async (orig) => ({
  ...(await orig<object>()),
  getGroups: vi.fn(async () => ({
    version_id: "v1", built: true, total: 1,
    groups: s.mode === "nogroup" ? [] : [{ check_id: "c1", module: "MARA", version_id: "v1", severity: "high", dimension: "completeness", message: "m", field: "MARA.MEINS", records: 40, population: 100, proposed: 0, open: 40, suggested_value: s.mode === "nosuggest" ? null : "EA", suggestion_basis: "rule", suggestion_share: 0.9 }],
  })),
  postSetValue: (...a: unknown[]) => s.setValue(...(a as [])),
}));

const wrap = () => renderWithQuery(<AletheiaProvider><ToastHost><MobileFinding id="f1" /></ToastHost></AletheiaProvider>);
beforeEach(() => { s.calls = 0; s.setValue.mockClear(); window.history.replaceState(null, "", "/work/findings/f1"); });

describe("MobileFinding", () => {
  it("shows the rule, its reach and the prefilled suggestion", async () => {
    s.mode = "ok";
    wrap();
    expect(await screen.findByDisplayValue("EA")).toBeTruthy();
    expect(screen.getByText(/40 of 100 records fail this rule/)).toBeTruthy();
    expect(screen.getByText("Fill the base unit")).toBeTruthy();
  });

  it("saves a typed value, and explains why Save is disabled while blank", async () => {
    s.mode = "nosuggest";
    wrap();
    const save = await screen.findByRole("button", { name: "Save this value" });
    expect(save.hasAttribute("disabled")).toBe(true);
    expect(save.getAttribute("title")).toBe("Type the value to write first.");
    expect(screen.queryByRole("button", { name: "Accept the suggestion" })).toBeNull();
    fireEvent.change(screen.getByTitle("The value written to every failing record"), { target: { value: "KG" } });
    fireEvent.click(save);
    await waitFor(() => expect(s.setValue).toHaveBeenCalledWith("c1", "KG", true, "v1"));
  });

  it("says when the rule has no group fix", async () => {
    s.mode = "nogroup";
    wrap();
    expect(await screen.findByText("This rule has no group fix. Open the findings board to work on single records.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save this value" })).toBeNull();
  });

  it("shows loading, and an error whose retry reads again", async () => {
    s.mode = "slow";
    const { unmount } = wrap();
    expect(screen.getByLabelText("Loading the finding")).toBeTruthy();
    unmount();
    s.mode = "fail";
    wrap();
    expect(await screen.findByText("The finding could not be loaded")).toBeTruthy();
    const before = s.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
  });
});
