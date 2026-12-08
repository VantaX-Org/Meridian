import { describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Fixes } from "./Fixes";

const s = vi.hoisted(() => ({ args: [] as unknown[] }));
vi.mock("@/lib/v2/object-queries", async (orig) => ({ ...(await orig<object>()), useWorkGroups: (...a: unknown[]) => { s.args = a; return q([]); } }));
vi.mock("@/ui/screens/work/fix/FixScreen", () => ({ FixScreen: ({ scope }: { scope: string }) => <p>fix screen for {scope}</p> }));

describe("Fixes tab", () => {
  it("is the one fix screen scoped to the object and run", () => {
    renderTab(<Fixes o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText(`fix screen for ${MODULE}`)).toBeTruthy();
    expect(s.args).toEqual([MODULE, "v1", true]);
  });

  it("waits for the runs before asking for work groups", () => {
    renderTab(<Fixes o={fakeRun({ runsLoading: true })} system="s1" module={MODULE} />);
    expect(s.args[2]).toBe(false);
  });
});
