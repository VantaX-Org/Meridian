import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AdvisoryChip, stateLabel, useAdvisorySet } from "./Advisory";

const m = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/rule-precision", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/rule-precision")>()), getRulePrecision: m.list }));
afterEach(() => vi.clearAllMocks());

function Probe() { const s = useAdvisorySet(); return <p>{[...s].sort().join(",") || "none"}</p>; }

describe("Advisory", () => {
  it("labels the chip and every state in words", () => {
    render(<AdvisoryChip />);
    expect(screen.getByText("Advisory")).toBeTruthy();
    expect(stateLabel("advisory")).toBe("Advisory");
    expect(stateLabel("shadow")).toBe("Shadow");
  });
  it("asks the server for advisory rules and collects their ids, and is empty while loading or on error", async () => {
    m.list.mockResolvedValue({ policy: {}, mode: "on", items: [{ check_id: "A", state: "advisory" }, { check_id: "B", state: "advisory" }], next: null });
    const a = renderWithQuery(<Probe />);
    expect(screen.getByText("none")).toBeTruthy();
    expect(await screen.findByText("A,B")).toBeTruthy();
    expect(m.list).toHaveBeenCalledWith(expect.objectContaining({ state: "advisory" }));
    a.unmount();
    m.list.mockRejectedValue(new Error("down"));
    renderWithQuery(<Probe />);
    expect(await screen.findByText("none")).toBeTruthy();
  });
});
