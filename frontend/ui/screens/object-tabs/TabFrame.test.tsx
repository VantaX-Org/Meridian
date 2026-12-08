import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import { MODULE, fakeRun, renderTab } from "./testkit";
import { TabFrame, objectPath } from "./TabFrame";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ objects: [] as unknown[] }));
vi.mock("@/lib/api/next/portfolio", async (orig) => ({ ...(await orig<object>()), usePortfolio: () => ({ data: { objects: s.objects } }) }));
vi.mock("@/lib/v2/queries", async (orig) => ({ ...(await orig<object>()), useLandscape: () => ({ data: { systems: [] } }) }));

const frame = (tab: Parameters<typeof TabFrame>[0]["tab"], module = MODULE) =>
  renderTab(<TabFrame o={fakeRun({ module })} system="s1" module={module} tab={tab} title="Body title"><p>body</p></TabFrame>);

describe("TabFrame", () => {
  it("hyphenates the module in object paths", () => {
    expect(objectPath("s1", "material_master", "rules")).toBe("/o/s1/material-master/rules");
    expect(objectPath("s1", "fi_gl")).toBe("/o/s1/fi-gl");
  });

  it("marks records active for a single record and lists extensions for material", () => {
    frame("record");
    const nav = screen.getByRole("navigation", { name: "Object screens" });
    expect(within(nav).getByRole("link", { name: "Records" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).getByRole("link", { name: "Extensions" }).getAttribute("href")).toBe("/o/s1/material-master/extensions");
    expect(within(nav).getByRole("link", { name: "Analysis" })).toBeTruthy();
    expect(screen.getByText("body")).toBeTruthy();
  });

  it("hides extensions where a record is never extended", () => {
    frame("rules", "fi_gl");
    const nav = screen.getByRole("navigation", { name: "Object screens" });
    expect(within(nav).queryByRole("link", { name: "Extensions" })).toBeNull();
    expect(within(nav).getByRole("link", { name: "Rules" }).getAttribute("aria-current")).toBe("page");
  });

  it("shows the clean cycle on runs only once the portfolio row is known", () => {
    s.objects = [];
    const { unmount } = frame("runs");
    expect(screen.queryByLabelText("Clean cycle")).toBeNull();
    unmount();
    s.objects = [{ module: MODULE, system_id: "s1", step: "clean", composite_score: 70 }];
    frame("runs");
    expect(screen.getAllByLabelText("Clean cycle").length).toBeGreaterThan(0);
  });
});
