import { afterEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { MergeImpact } from "./MergeImpact";

const m = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("@/lib/api/v2/key-forecast", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/key-forecast")>()), getMergeImpact: m.get }));
afterEach(() => vi.clearAllMocks());

describe("MergeImpact", () => {
  it("shows one line per forecast that maps the numbers", async () => {
    m.get.mockResolvedValue({ cross_system: true, scenarios: [{ id: "k", name: "Wave 1", source_key: "100201", target_key: "900201", status: "forecast" }] });
    renderWithQuery(<MergeImpact domain="material" survivor="a" merged="b" />);
    expect(await screen.findByText("This merge maps 100201 to 900201 in the forecast Wave 1.")).toBeTruthy();
  });
  it("shows nothing while loading, when not cross system, empty, or on error", async () => {
    m.get.mockReturnValueOnce(new Promise(() => undefined));
    const a = renderWithQuery(<MergeImpact domain="material" survivor="a" merged="b" />);
    expect(a.container.textContent).toBe("");
    a.unmount();
    m.get.mockResolvedValue({ cross_system: false, scenarios: [{ id: "k", name: "W", source_key: "1", target_key: "2", status: "forecast" }] });
    const b = renderWithQuery(<MergeImpact domain="material" survivor="a" merged="b" />);
    await waitFor(() => expect(m.get).toHaveBeenCalledTimes(2));
    expect(b.container.textContent).toBe("");
    b.unmount();
    m.get.mockRejectedValue(new Error("down"));
    const c = renderWithQuery(<MergeImpact domain="material" survivor="a" merged="b" />);
    await waitFor(() => expect(m.get).toHaveBeenCalledTimes(3));
    expect(c.container.textContent).toBe("");
  });
});
