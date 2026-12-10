import { fireEvent, render, screen, act } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { BrandArt, CycleBoard, CountryGates, DqsTriple, Heatmap, heatBand, Logo, Mark, ModeSwitch, ObjectCard, PairCompare, ReadinessMap, RuleBuilder, WaveList, TabBar } from "./index";
import { fit } from "./ReadinessMap";
import { DelayedSkeleton, NothingPulled, NotAssigned, PullProgress, RowsRejected, SapUnreachable, NoMatch, QueueClear, StaleData } from "./DStates";

const card = (module: string, step: 1 | 2 | 3 | 4 | 5 | 6, s: number | null = 78) => ({ module, label: module.toUpperCase(), composite_score: s, previous_score: 70, step, run_number: 3, trend: [60, 65, 70, 74, 78] });
const cl = { run: "Run 3", action: "Go", notScored: "Not scored", ruler: "Gates" };

describe("PullProgress", () => {
  it("is indeterminate without a total", () => {
    const { container } = render(<PullProgress object="Material" done={5} total={null} onStop={() => undefined} />);
    expect(container.querySelector("progress")?.hasAttribute("value")).toBe(false);
  });
});

describe("brand", () => {
  it("Mark and Logo render token fills only", () => {
    const { container } = render(<><Mark title="Meridian" /><Logo name="Meridian" /></>);
    expect(container.innerHTML).not.toMatch(/#[0-9A-Fa-f]{6}/);
    expect(screen.getByText("Meridian")).toBeTruthy();
  });
  it("BrandArt is pure svg", () => { const { container } = render(<BrandArt label="art" />); expect(container.querySelector("svg")).toBeTruthy(); expect(container.innerHTML).not.toMatch(/#[0-9A-Fa-f]{6}/); });
});

describe("cycle", () => {
  it("places cards by step with counts", () => {
    render(<CycleBoard names={["Pull", "Export", "Fix", "Import", "Score", "Load"]} objects={[card("mat", 3), card("cus", 3), card("sf", 6)]} label="Cycle" columnLabel={(s, n, c) => `${s} ${n} ${c}`} cardLabels={() => cl} empty={() => "None"} />);
    expect(screen.getByRole("region", { name: "3 Fix 2" })).toBeTruthy();
    expect(screen.getAllByText("None")).toHaveLength(4);
  });
  it("ObjectCard action and unscored", () => {
    const f = vi.fn(); render(<ObjectCard data={card("mat", 1, null)} labels={cl} onAction={f} />);
    expect(screen.getByText("Not scored")).toBeTruthy(); fireEvent.click(screen.getByRole("button", { name: "Go" })); expect(f).toHaveBeenCalled();
  });
});

describe("maps", () => {
  it("ReadinessMap stacks colliding markers", () => {
    render(<ReadinessMap ariaLabel="map" zoneLabels={{ stop: "Held", watch: "Between", go: "Ready" }} items={[{ module: "a", label: "A", composite_score: 80 }, { module: "b", label: "B", composite_score: 82 }, { module: "c", label: "C", composite_score: 20 }]} />);
    const rows = screen.getAllByTestId("rmap-mark").map((m) => m.getAttribute("data-row"));
    expect(rows).toEqual(["0", "0", "1"]);
  });
  it("ReadinessMap cuts long labels to their slot and keeps the full text as a tooltip", () => {
    const long = "Business partner customer sales area extension";
    render(<ReadinessMap ariaLabel="map" zoneLabels={{ stop: "Held", watch: "Kappung bei 85 Punkten", go: "Ready" }} items={[{ module: "a", label: long, composite_score: 71 }, { module: "b", label: "B", composite_score: 99 }]} />);
    const mark = screen.getAllByTestId("rmap-mark")[0];
    expect(mark.querySelector("title")?.textContent).toBe(`${long} 71`);
    const shown = mark.querySelector("text")?.textContent ?? "";
    expect(shown.endsWith("\u2026 71")).toBe(true);
    // Markers in one row sit at least 160px apart; the dot offset is 9px, so the text must end before 151px.
    expect(shown.length * 6.5).toBeLessThan(151);
  });
  it("fit keeps short text and cuts zone names to the zone width at 1440, 390 and 320 px", () => {
    expect(fit("Go", 40)).toBe("Go");
    // At 390 and 320 px the ruler is its 160px minimum; from 60 to 100 the 70-85 zone is 60px wide.
    for (const zone of [60, 30, 10]) expect(fit("Cap at 85", zone - 8).length * 6.5).toBeLessThanOrEqual(Math.max(0, zone - 8));
    expect(fit("Cap at 85", 220)).toBe("Cap at 85"); // 1440 px: ruler about 736px, zone about 220px.
    expect(fit("x", 6)).toBe("");
  });
  it("DqsTriple shows three scores and reason", () => {
    render(<DqsTriple nameOf={(m) => m} labels={{ source: "S", projected: "P", actual: "A", na: "n/a", reasonSourceToProjected: "fixes", reasonProjectedToActual: "x" }} scores={[{ module: "m", source: 60, projected: 80, actual: null, actual_reason: "not loaded" }]} />);
    expect(screen.getByText("60")).toBeTruthy(); expect(screen.getByText("n/a")).toBeTruthy(); expect(screen.getByText("not loaded")).toBeTruthy();
  });
  it("Heatmap prints values and bands", () => {
    expect(heatBand(95)).toBe(5); expect(heatBand(10)).toBe(1);
    render(<Heatmap ariaLabel="h" naLabel="-" nameOf={(m) => m} dimName={(d) => d} dimensions={["c", "v"]} rows={[{ module: "m", scores: { c: 92, v: null } }]} />);
    expect(screen.getByText("92").getAttribute("data-band")).toBe("5"); expect(screen.getByText("-").getAttribute("data-band")).toBe("none");
  });
  it("CountryGates tones by gate", () => {
    render(<CountryGates label="c" noScore="none" rows={[{ code: "ZA", name: "South Africa", score: 90 }, { code: "BW", name: "Botswana", score: null }]} />);
    expect(screen.getAllByTestId("country-gate").map((e) => e.getAttribute("data-tone"))).toEqual(["go", "none"]);
  });
});

describe("controls", () => {
  const ml = { group: "Mode", manual: "Manual", auto: "Auto", confirmTitle: "Switch?", confirmBody: "Fixes apply by themselves.", confirm: "Switch", cancel: "Cancel" };
  it("ModeSwitch confirms Auto, not Manual", () => {
    const f = vi.fn(); const { rerender } = render(<ModeSwitch object="m" mode="manual" labels={ml} onChange={f} />);
    fireEvent.click(screen.getByRole("radio", { name: "Auto" })); expect(f).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Switch" })); expect(f).toHaveBeenCalledWith("auto");
    rerender(<ModeSwitch object="m" mode="auto" labels={ml} onChange={f} />);
    fireEvent.click(screen.getByRole("radio", { name: "Manual" })); expect(f).toHaveBeenLastCalledWith("manual");
  });
  it("PairCompare marks differences and picks", () => {
    const f = vi.fn();
    render(<PairCompare headA="A" headB="B" differsLabel="differs" blankLabel="blank" pickLabel={(l, s) => `${l} ${s}`} choice={{}} onChoose={f} fields={[{ field: "n", label: "Name", a: "X", b: "Y" }, { field: "c", label: "City", a: "Z", b: "Z" }]} />);
    expect(screen.getAllByText("differs")).toHaveLength(1);
    fireEvent.click(screen.getByLabelText("Name b")); expect(f).toHaveBeenCalledWith("n", "b");
  });
  it("WaveList names dependencies", () => {
    render(<WaveList label="w" noDeps="none" dependsLabel={(n) => `after ${n}`} statusLabel={{ loaded: "Loaded", ready: "Ready", held: "Held" }} waves={[{ id: "1", name: "Org", status: "loaded", depends_on: [] }, { id: "2", name: "People", status: "held", depends_on: ["1"] }]} />);
    expect(screen.getByText("after Org")).toBeTruthy(); expect(screen.getByText("Held")).toBeTruthy();
  });
  it("RuleBuilder dry-runs only when complete", () => {
    const f = vi.fn(); const l = { field: "Field", condition: "Condition", value: "Value", severity: "Severity", dryRun: "Dry run", save: "Save", result: "Result" };
    const p = { fields: [{ value: "f", label: "F" }], conditions: [{ value: "c", label: "C" }], severities: [{ value: "high" as const, label: "High" }], labels: l, onDryRun: f, onSave: () => {}, onChange: () => {}, result: <p>12 hits</p> };
    const { rerender } = render(<RuleBuilder {...p} draft={{ field: "", condition: "", value: "", severity: "high" }} />);
    expect((screen.getByRole("button", { name: "Dry run" }) as HTMLButtonElement).disabled).toBe(true);
    rerender(<RuleBuilder {...p} draft={{ field: "f", condition: "c", value: "", severity: "high" }} />);
    fireEvent.click(screen.getByRole("button", { name: "Dry run" })); expect(f).toHaveBeenCalled(); expect(screen.getByText("12 hits")).toBeTruthy();
  });
  it("TabBar opens More", () => {
    render(<TabBar label="Tabs" tabs={[{ id: "h", label: "Home", href: "/", active: true }]} more={{ label: "More", items: [{ id: "l", label: "Load", href: "/load" }] }} />);
    fireEvent.click(screen.getByRole("button", { name: "More" })); expect(screen.getByRole("menuitem", { name: "Load" })).toBeTruthy();
  });
});

describe("states", () => {
  it("skeleton waits 300ms", () => {
    vi.useFakeTimers(); render(<DelayedSkeleton label="busy" />);
    expect(screen.queryByRole("status")).toBeNull(); act(() => { vi.advanceTimersByTime(300); }); expect(screen.getByRole("status")).toBeTruthy(); vi.useRealTimers();
  });
  it("each state has one action", () => {
    const f = vi.fn();
    const all = [<NothingPulled key="1" object="Material" onPull={f} />, <QueueClear key="2" onAll={f} />, <NoMatch key="3" onClear={f} />, <PullProgress key="4" object="Material" done={5} total={10} onStop={f} />, <StaleData key="5" age="3 days" onRefresh={f} />, <SapUnreachable key="6" system="KMP" onRetry={f} />, <RowsRejected key="7" bad={14} total={1240} onDownload={f} />, <NotAssigned key="8" object="Material" onBack={f} />];
    for (const s of all) { const { unmount } = render(s); expect(screen.getAllByRole("button")).toHaveLength(1); fireEvent.click(screen.getByRole("button")); unmount(); }
    expect(f).toHaveBeenCalledTimes(8);
  });
});
