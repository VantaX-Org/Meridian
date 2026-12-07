import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { ClusterCompare } from "./ClusterCompare";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/match?fixture=1"); });
afterEach(() => undo());

describe("cluster compare", () => {
  it("says why there is nothing to compare", async () => {
    renderWithQuery(<AletheiaProvider><ClusterCompare domain="customer" clusters={[]} busy={false} onMerge={vi.fn()} onNotSame={vi.fn()} onSideBySide={vi.fn()} /></AletheiaProvider>);
    expect(await screen.findByText("No clusters to compare")).toBeTruthy();
  });
});
