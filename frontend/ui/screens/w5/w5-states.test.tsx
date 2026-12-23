import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { resetWorkFixture } from "@/lib/api/v2/fixtures";
import { GateReviewSheet } from "@/ui/screens/rules/GateReview";
import { IntentCheck } from "@/ui/screens/rules/IntentCheck";
import { AttributeReviewSheet } from "@/ui/screens/object-tabs/AttributeReview";
import { AttributesCard } from "@/ui/screens/object-tabs/AttributesCard";
import { RulePackPanel } from "@/ui/screens/admin/access/RulePackPanel";
import * as attrs from "@/lib/api/v2/attributes";
import * as packs from "@/lib/api/v2/rule-packs";
import * as gate from "@/lib/api/v2/rule-gate";

vi.mock("@/lib/api/v2/attributes", async (orig) => { const m = await orig<typeof import("@/lib/api/v2/attributes")>(); return { ...m, decideAttrs: vi.fn(m.decideAttrs), startAttrRun: vi.fn(m.startAttrRun) }; });
vi.mock("@/lib/api/v2/rule-packs", async (orig) => { const m = await orig<typeof import("@/lib/api/v2/rule-packs")>(); return { ...m, applyPack: vi.fn(m.applyPack) }; });
vi.mock("@/lib/api/v2/rule-gate", async (orig) => { const m = await orig<typeof import("@/lib/api/v2/rule-gate")>(); return { ...m, topUpReview: vi.fn(m.topUpReview) }; });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/x?fixture=1"); resetWorkFixture(); vi.clearAllMocks(); });
afterEach(() => { cleanup(); undo(); });
const mount = (ui: ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AletheiaProvider>{ui}</AletheiaProvider></QueryClientProvider>);

/** A pack file as the export writes it; `name` containing "tampered" makes the fixture fail its signature check. */
function packFile(name: string, signature: { signer: string; key_id: string } | null): File {
  const json = JSON.stringify({ format: "meridian.rule-pack", version: 1, pack: { id: "finance-core", version: "3", name, layers: ["global"] }, sections: {}, guard: { stripped: [], excluded: [] }, signature });
  return Object.assign(new File([json], "finance-core-3.mrp.json", { type: "application/json" }), { text: async () => json });
}
const load = async (container: HTMLElement, f: File) => { fireEvent.change(container.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [f] } }); };

describe("RulePackPanel import", () => {
  it("a file changed after signing cannot be applied", async () => {
    const { container } = mount(<RulePackPanel edit />);
    await load(container, packFile("Finance core tampered", { signer: "tenant", key_id: "11aa22bb33cc44dd" }));
    expect((await screen.findAllByText("The file was changed after it was signed")).length).toBeGreaterThan(0);
    expect((screen.getByRole("button", { name: "Apply the pack" }) as HTMLButtonElement).disabled).toBe(true);
  });
  it("a pack from a key you trust applies, and a conflict keeps the local value unless you take the pack's", async () => {
    const { container } = mount(<RulePackPanel edit />);
    await load(container, packFile("Finance core", { signer: "tenant", key_id: "11aa22bb33cc44dd" }));
    const legend = await screen.findByText("Changed here since an earlier import");
    const choice = within(legend.closest("fieldset") as HTMLElement).getByRole("combobox") as HTMLSelectElement;
    expect(choice.value).toBe("keep");
    fireEvent.change(choice, { target: { value: "pack" } });
    expect(choice.value).toBe("pack");
    fireEvent.click(screen.getByRole("button", { name: "Apply the pack" }));
    await waitFor(() => expect(packs.applyPack).toHaveBeenCalled());
    expect(vi.mocked(packs.applyPack).mock.calls[0][1]).toEqual(["entries:country:ZA:FI021"]);
    expect(await screen.findByText(/Pack applied/)).toBeTruthy();
  });
  it("a pack that is not signed cannot be applied", async () => {
    const { container } = mount(<RulePackPanel edit />);
    await load(container, packFile("Finance core", null));
    expect(await screen.findByText("Not signed")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Apply the pack" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("attributes", () => {
  it("correcting a value asks for the new value, then saves it as a correction", async () => {
    mount(<AttributeReviewSheet arg={{ module: "material_master", runId: "ar-1" }} />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Correct" }))[0]);
    const value = (await screen.findByLabelText("Value")) as HTMLInputElement;
    fireEvent.change(value, { target: { value: "65" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(attrs.decideAttrs).toHaveBeenCalled());
    expect(vi.mocked(attrs.decideAttrs).mock.calls[0][0]).toMatchObject({ action: "correct", corrected: { value: "65" } });
  });
  it("names the classification tables a run needs when the extraction does not hold them", async () => {
    vi.mocked(attrs.startAttrRun).mockRejectedValueOnce(Object.assign(new Error("conflict"), { response: { status: 409, data: { detail: "classification_tables_missing", tables: ["CABN", "AUSP"] } } }));
    mount(<AttributesCard module="material_master" runId={null} />);
    fireEvent.click(await screen.findByRole("button", { name: "Find attributes" }));
    expect(await screen.findByText(/Missing: CABN, AUSP/)).toBeTruthy();
  });
  it("reads the missing tables only from that 409", () => {
    expect(attrs.missingTablesOf409({ response: { status: 409, data: { detail: "run_already_active" } } })).toBeNull();
    expect(attrs.missingTablesOf409({ response: { status: 500 } })).toBeNull();
  });
});

describe("IntentCheck", () => {
  it("an answer that differs from what the rule does says so and blocks approval", async () => {
    mount(<IntentCheck draftId="d-1" description="Flag finished goods without a material group." />);
    fireEvent.click(await screen.findByRole("button", { name: "Check what the rule does" }));
    await screen.findByText("You asked for");
    fireEvent.click(screen.getAllByRole("button", { name: "No, it should pass" })[0]);
    expect(await screen.findByText("The rule does not do what you asked")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Approve and send to sample review" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("GateReviewSheet result", () => {
  it("says why a review did not pass and offers one top-up, once", async () => {
    mount(<GateReviewSheet arg={{ id: "gr-4" }} />);
    expect(await screen.findByText(/Not passed: 4 of 12 should not be flagged/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Review 30 more/ }));
    await waitFor(() => expect(gate.topUpReview).toHaveBeenCalledWith("gr-4"));
    await waitFor(() => expect(screen.queryByRole("button", { name: /Review 30 more/ })).toBeNull());
  });
  it("says a passed review is at least as precise as its lower bound", async () => {
    mount(<GateReviewSheet arg={{ id: "gr-2" }} />);
    expect(await screen.findByText(/Passed: at least 83% precise/)).toBeTruthy();
  });
  it("says a review on trial is too thin to judge", async () => {
    mount(<GateReviewSheet arg={{ id: "gr-3" }} />);
    expect(await screen.findByText(/On trial: too few failing records/)).toBeTruthy();
  });
});

describe("the 409 of a sample review", () => {
  const review = { id: "gr-9" } as gate.GateReview;
  it("reads the top-level shape of the gate routes and the nested one of the layers route", () => {
    expect(gate.reviewOf409({ response: { status: 409, data: { detail: "sample_review_required", review } } })).toBe(review);
    expect(gate.reviewOf409({ response: { status: 409, data: { detail: { detail: "sample_review_required", review } } } })).toBe(review);
    expect(gate.reviewOf409({ response: { status: 409, data: { detail: "intent_check_required" } } })).toBeNull();
    expect(gate.reviewOf409({ response: { status: 422, data: { detail: "sample_review_required", review } } })).toBeNull();
  });
});
