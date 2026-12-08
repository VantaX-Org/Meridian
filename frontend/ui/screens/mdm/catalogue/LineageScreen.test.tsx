import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as lineage from "@/lib/api/v2/lineage";
import { LineageScreen } from "./LineageScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/lineage", async (orig) => ({ ...(await orig<typeof lineage>()), getRuleLineage: vi.fn(), getLineageModel: vi.fn() }));

const real = await vi.importActual<typeof lineage>("@/lib/api/v2/lineage");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/lineage?fixture=1");
  vi.mocked(lineage.getRuleLineage).mockReset().mockImplementation(real.getRuleLineage);
  vi.mocked(lineage.getLineageModel).mockReset().mockImplementation(real.getLineageModel);
});

const show = () => renderWithQuery(<AletheiaProvider><LineageScreen /></AletheiaProvider>);

describe("LineageScreen", () => {
  it("draws the graph of the default rule and follows a new rule", async () => {
    show();
    expect(await screen.findByRole("tab", { name: "Rule graph" })).toBeTruthy();
    await waitFor(() => expect(lineage.getRuleLineage).toHaveBeenCalledWith("MM142"));
    fireEvent.change(screen.getByLabelText("Rule"), { target: { value: "MM001" } });
    await waitFor(() => expect(lineage.getRuleLineage).toHaveBeenCalledWith("MM001"));
  });

  it("says when a rule has no lineage", async () => {
    vi.mocked(lineage.getRuleLineage).mockResolvedValue({ nodes: [], edges: [] } as unknown as Awaited<ReturnType<typeof lineage.getRuleLineage>>);
    show();
    expect(await screen.findByText("No lineage for this rule")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(lineage.getRuleLineage).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(lineage.getRuleLineage).toHaveBeenCalledTimes(2));
  });
});
