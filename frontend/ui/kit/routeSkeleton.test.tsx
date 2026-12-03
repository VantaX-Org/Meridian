import { readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import type React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RouteSkeleton } from "./states";

const APP = join(__dirname, "..", "..", "app", "(app)");
const MAIN = ["", "runs", "rules", "load", "monitor", "admin", "requests", "people", "insights", "reports", "o", "work", "o/[system]/[module]"];

describe("route loading skeletons", () => {
  it("every main route has a loading.tsx", () => {
    for (const r of MAIN) expect(statSync(join(APP, r, "loading.tsx")).isFile(), r).toBe(true);
    expect(readdirSync(APP)).toContain("loading.tsx");
  });

  it("each loading.tsx renders the kit skeleton", async () => {
    for (const r of MAIN) {
      const mod = (await import(/* @vite-ignore */ join(APP, r, "loading.tsx"))) as { default: () => React.ReactElement };
      const { container, unmount } = render(mod.default());
      const el = container.querySelector("[data-route-skeleton]");
      expect(el?.getAttribute("aria-busy"), r).toBe("true");
      expect(el?.getAttribute("data-route-skeleton")).toBe(r.includes("[module]") ? "object" : "list");
      unmount();
    }
  });

  it("names each placeholder for screen readers", () => {
    render(<RouteSkeleton kind="object" />);
    expect(screen.getByRole("status", { name: "Loading the object" })).toBeTruthy();
    expect(screen.getByRole("status", { name: "Loading the rows" })).toBeTruthy();
  });
});
