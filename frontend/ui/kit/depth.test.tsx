import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { phoneTabs } from "./TabBar";
import { RunLines } from "./RunLines";
import { ObjectCard } from "./ObjectCard";

// Design depth batch 0: tiers, press states, phone tab rule and pixel-true charts.
const css = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");
const kit = css("kit/kit.css");
const tokens = css("tokens.css");

describe("depth tokens and tiers", () => {
  it("kit.css never uses the retired primary token", () => {
    expect(kit.includes("--mx-primary")).toBe(false);
  });
  it("every new depth token is defined in light, dark and the system-dark block", () => {
    for (const name of ["recess", "raised", "elev-card", "elev-card-hover", "elev-card-press", "elev-2", "elev-3", "elev-inset", "elev-bar-up", "elev-dock"]) {
      const n = tokens.match(new RegExp(`--mx-${name}:`, "g"))?.length ?? 0;
      expect(n, name).toBe(3);
    }
  });
  it("dark raised card fill is lighter than the recess column fill", () => {
    const dark = tokens.slice(tokens.indexOf('html[data-theme="dark"]'));
    const hex = (k: string) => parseInt((dark.match(new RegExp(`--mx-${k}: #([0-9A-Fa-f]{6})`)) ?? ["", "000000"])[1], 16);
    const lum = (v: number) => ((v >> 16) & 255) + ((v >> 8) & 255) + (v & 255);
    expect(lum(hex("raised"))).toBeGreaterThan(lum(hex("recess")));
  });
  it("buttons, cards, tabs and phone tabs each have a press state", () => {
    const all = kit + tokens;
    for (const sel of ["mx-btn", "mx-ocard", "mx-tab", "mx-tabbar-i"]) expect(all, sel).toMatch(new RegExp(`\\.${sel}(\\[[^\\]]*\\])?:active`));
  });
  it("object card rests on elev-card and lifts on hover", () => {
    expect(kit).toMatch(/\.mx-ocard \{[^}]*box-shadow: var\(--mx-elev-card\)/);
    expect(tokens).toMatch(/\.mx-ocard:hover[^{]*\{[^}]*--mx-elev-card-hover|\.mx-ocard:hover[\s\S]{0,200}elev-card-hover/);
  });
  it("chart text is 11px and reduced motion zeroes durations", () => {
    expect(kit).toMatch(/\.mx-plot svg text[^{]*\{[^}]*font-size: var\(--mx-fs-micro\)/);
    expect(tokens).toMatch(/prefers-reduced-motion: reduce[\s\S]*--mx-stagger: 0ms/);
  });
});

describe("phoneTabs", () => {
  const sec = (id: string, active = false) => ({ id, label: id, href: `/${id}`, active });
  it("moves Monitor into More", () => {
    const p = phoneTabs([sec("home"), sec("objects"), sec("monitor")], [{ id: "help", label: "Help", href: "/help" }], "Nav", "More");
    expect(p.tabs.map((t) => t.id)).toEqual(["home", "objects"]);
    expect(p.more.items.map((m) => m.id)).toEqual(["monitor", "help"]);
  });
  it("More is current only when no tab is", () => {
    expect(phoneTabs([sec("home", true), sec("monitor")], [], "Nav", "More").more.active).toBe(false);
    expect(phoneTabs([sec("home"), sec("monitor", true)], [], "Nav", "More").more.active).toBe(true);
  });
});

describe("pixel-true charts", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("RunLines viewBox follows the measured box", () => {
    let cb: ResizeObserverCallback = () => undefined;
    vi.stubGlobal("ResizeObserver", class { constructor(c: ResizeObserverCallback) { cb = c; } observe() { /* test stub */ } disconnect() { /* test stub */ } });
    const pts = [1, 2, 3].map((n) => ({ n, axis: `Run ${n}`, shown: 60 + n * 5, measured: null }));
    const { container } = render(<RunLines points={pts} labels={{ shown: "Shown", measured: "Measured", go: "Go", gate: "Gate" }} ariaLabel="Score by run" />);
    act(() => cb([{ contentRect: { width: 390, height: 160 } } as ResizeObserverEntry], {} as ResizeObserver));
    expect(container.querySelector("svg")?.getAttribute("viewBox")).toBe("0 0 390 160");
  });
});

describe("object card", () => {
  it("has a stretched link, gate ticks and a toned score; no middle dot in the sub line", () => {
    const { container } = render(<ObjectCard href="/o/mat" data={{ module: "mat", label: "Material", composite_score: 88, previous_score: 84, step: 5, run_number: 5, trend: [70, 80, 88] }} labels={{ run: "Run 5", action: "Score", notScored: "-", delta: "+4 since last run", ruler: "Ruler" }} />);
    expect(container.querySelector("a.mx-ocard-link")?.getAttribute("href")).toBe("/o/mat");
    expect(container.querySelectorAll(".mx-ocard-tick")).toHaveLength(2);
    expect(container.querySelector(".mx-ocard-score")?.getAttribute("data-tone")).toBe("go");
    expect(container.querySelector(".mx-ocard-sub")?.textContent).toBe("Run 5, +4 since last run");
    expect(container.querySelector(".mx-ocard-spark circle")).toBeTruthy();
  });
});
