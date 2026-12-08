import { describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { MODULE, renderTab } from "./testkit";
import { Screen } from "./Screen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ loading: false }));
vi.mock("@/ui/screens/object/useObjectRun", async () => {
  const { fakeRun: run } = await import("./testkit");
  return { useObjectRun: () => run({ runsLoading: s.loading }) };
});
vi.mock("./Trend", () => ({ Trend: () => <p>trend body</p> }));
vi.mock("./Readiness", () => ({ Readiness: () => <p>readiness body</p> }));
vi.mock("./Records", () => ({ Records: () => <p>records body</p>, PostClean: () => null, sevLabel: (x: string) => x }));
vi.mock("@/lib/api/next/portfolio", async (orig) => ({ ...(await orig<object>()), usePortfolio: () => ({ data: undefined }) }));

describe("Object sub-screen", () => {
  it("frames the chosen tab with its title", () => {
    s.loading = false;
    renderTab(<Screen tab="trend" system="s1" module={MODULE} />);
    expect(screen.getByText("trend body")).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Object screens" })).toBeTruthy();
  });

  it("waits for the run, except on tabs that do not need one", () => {
    s.loading = true;
    const { unmount } = renderTab(<Screen tab="trend" system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading the run")).toBeTruthy();
    expect(screen.queryByText("trend body")).toBeNull();
    unmount();
    renderTab(<Screen tab="readiness" system="s1" module={MODULE} />);
    expect(screen.getByText("readiness body")).toBeTruthy();
  });

  it("lets records draw its own frame once loaded", () => {
    s.loading = false;
    renderTab(<Screen tab="records" system="s1" module={MODULE} />);
    expect(screen.getByText("records body")).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Object screens" })).toBeNull();
  });
});
