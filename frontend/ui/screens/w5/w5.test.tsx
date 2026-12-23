import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, TextSpan } from "@/ui/kit";
import { resetWorkFixture } from "@/lib/api/v2/fixtures";
import { GateReviewSheet } from "@/ui/screens/rules/GateReview";
import { IntentCheck } from "@/ui/screens/rules/IntentCheck";
import { AttributeReviewSheet } from "@/ui/screens/object-tabs/AttributeReview";
import { ContractRecords, changedBy } from "@/ui/screens/people/ContractRecords";
import { RulePackPanel, signatureState } from "@/ui/screens/admin/access/RulePackPanel";

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/x?fixture=1"); resetWorkFixture(); });
afterEach(() => { cleanup(); undo(); });
const mount = (ui: ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AletheiaProvider>{ui}</AletheiaProvider></QueryClientProvider>);

describe("TextSpan", () => {
  it("marks the characters at the offsets", () => {
    const { container } = render(<TextSpan text="Bolt M8 x 40" start={5} end={7} />);
    expect(container.querySelector("mark")?.textContent).toBe("M8");
  });
  it("marks nothing and says so for a wrong offset", () => {
    const { container } = render(<TextSpan text="Bolt" start={9} end={12} />);
    expect(container.querySelector("mark")).toBeNull();
    expect(screen.getByText("The marked place is outside the text.")).toBeTruthy();
  });
});

describe("signatureState and changedBy", () => {
  it("names each signature case by the reason code", () => {
    expect(signatureState({ verified: false, signer: "tenant", key_id: "k1", code: "tampered" })).toMatchObject({ tone: "stop", tampered: true });
    expect(signatureState({ verified: true, signer: "tenant", key_id: "k1", code: null }).tone).toBe("go");
    expect(signatureState({ verified: false, signer: "none", key_id: null, code: "unsigned" })).toMatchObject({ tone: "watch", tampered: false });
    expect(signatureState({ verified: false, signer: "tenant", key_id: "k1", code: "untrusted_key" })).toMatchObject({ tone: "watch", tampered: false });
    expect(signatureState({ verified: false, signer: "vendor", key_id: "k1", code: "vendor_invalid" }).tone).toBe("stop");
  });
  it("says who changed a record and falls back when it is unknown", () => {
    expect(changedBy({ changed_by: "AUSER", changed_tcode: "MM02", changed_at: "2026-12-01T10:00:00Z" })).toContain("AUSER");
    expect(changedBy({ changed_by: null, changed_tcode: null, changed_at: null })).toContain("no change document");
  });
});

describe("GateReviewSheet", () => {
  it("shows the loading state, then the sample to judge", async () => {
    mount(<GateReviewSheet arg={{ id: "gr-1" }} />);
    expect(screen.getByRole("status", { name: "Drawing the sample" })).toBeTruthy();
    expect((await screen.findAllByText("Right to flag")).length).toBeGreaterThan(0);
  });
  it("shows the error with Try again for an unknown review", async () => {
    mount(<GateReviewSheet arg={{ id: "gr-999" }} />);
    expect(await screen.findByText("The sample could not be drawn")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
  it("saves an answer per click", async () => {
    mount(<GateReviewSheet arg={{ id: "gr-1" }} />);
    fireEvent.click((await screen.findAllByRole("button", { name: /Right to flag/ }))[0]);
    await waitFor(() => expect(screen.getAllByText(/Records with an answer/).length).toBeGreaterThan(0));
  });
});

describe("IntentCheck", () => {
  it("shows both columns", async () => {
    mount(<IntentCheck draftId="d-1" description="Flag finished goods without a material group." />);
    fireEvent.click(await screen.findByRole("button", { name: "Check what the rule does" }));
    expect(await screen.findByText("You asked for")).toBeTruthy();
    expect(screen.getByText("The rule does this")).toBeTruthy();
  });
});

describe("AttributeReviewSheet", () => {
  it("marks the found span in the source text", async () => {
    const { container } = mount(<AttributeReviewSheet arg={{ module: "material_master", runId: "ar-1" }} />);
    await waitFor(() => expect(container.querySelector("mark")).not.toBeNull());
  });
  it("shows an error with Try again when the run is unknown", async () => {
    mount(<AttributeReviewSheet arg={{ module: "material_master", runId: "ar-999" }} />);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("ContractRecords", () => {
  it("lists the changed records that break the contract", async () => {
    mount(<ContractRecords id="ct-1" />);
    expect(await screen.findByText("Changed records that break a rule")).toBeTruthy();
  });
  it("hides when the contract has no record rules (404)", async () => {
    const { container } = mount(<ContractRecords id="ct-none" />);
    await waitFor(() => expect(container.textContent).not.toContain("Loading changed records"));
    expect(container.textContent).not.toContain("Changed records that break a rule");
  });
});

describe("RulePackPanel", () => {
  it("shows layers, keys and history", async () => {
    mount(<RulePackPanel edit />);
    expect((await screen.findAllByText("Regions and countries")).length).toBeGreaterThan(0);
    expect(await screen.findByText("Trusted keys")).toBeTruthy();
    expect(await screen.findByText("Export and sign")).toBeTruthy();
  });
});
