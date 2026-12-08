import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { resetWorkFixture } from "@/lib/api/v2/fixtures";
import { batchFixtureDetail, patchBatchItemFixture } from "@/lib/api/v2/fixtures/work-fixture";
import { simulateFixture } from "@/lib/api/v2/fixtures/step9";
import { BatchHistory } from "./BatchHistory";
import { ApproveImpact } from "./ApproveImpact";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { resetWorkFixture(); undo = stubLayout(); window.history.replaceState(null, "", "/approvals?fixture=1"); });
afterEach(() => undo());

describe("batch history", () => {
  it("lists who changed which value, from what to what", async () => {
    renderWithQuery(<BatchHistory batchId="B-241" />);
    const list = within(await screen.findByRole("list", { name: "History" }));
    expect(list.getAllByText(/^Demo steward changed /).length).toBeGreaterThan(0);
    expect(list.getAllByText(/changed/).length).toBeGreaterThan(0);
    expect(list.getAllByText(/^From .+ to .+$/).length).toBeGreaterThan(0);
  });

  it("shows an edit by Demo user and filters to one item", async () => {
    const [item, other] = batchFixtureDetail("B-244").items;
    patchBatchItemFixture("B-244", item.id, "KG");
    patchBatchItemFixture("B-244", other.id, "ST");
    renderWithQuery(<BatchHistory batchId="B-244" />);
    expect((await screen.findAllByText(/^Demo user changed/)).length).toBe(2);
    fireEvent.change(screen.getByLabelText("Item"), { target: { value: item.id } });
    const list = within(screen.getByRole("list", { name: "History" }));
    expect(list.getAllByText(/changed/).length).toBe(1);
    expect(list.getByText(/to KG$/)).toBeTruthy();
  });
});

describe("approve impact", () => {
  it("says what approving the batch does to the score, from the simulation", async () => {
    const r = simulateFixture({ module: "material_master", batches: ["B-244"] });
    expect(r.after.score).not.toBeNull();
    renderWithQuery(<ApproveImpact batchId="B-244" modules={["material_master"]} records={12} />);
    const line = await screen.findByText(/^Approving this batch: DQS .+ to .+ \(.+\), 12 records, \d+ rules$/);
    expect(line.textContent).toContain(`rules`);
  });

  it("renders nothing for a batch without objects", () => {
    const { container } = renderWithQuery(<ApproveImpact batchId="B-244" modules={[]} />);
    expect(container.textContent).toBe("");
  });
});
