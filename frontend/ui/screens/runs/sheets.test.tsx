import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const id = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/runs?fixture=1"); });
afterEach(() => undo());
const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);

import { SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { RUN_SHEETS } from "./sheets";

describe("run sheets", () => {
  it("defines the five sheets, each with a label and a renderer", () => {
    expect(Object.keys(RUN_SHEETS).sort()).toEqual(["compare", "cycle", "extract-target", "run-replay", "upload"]);
    for (const s of Object.values(RUN_SHEETS)) { expect(s.label).toBeTruthy(); expect(typeof s.render).toBe("function"); }
    expect(SHEETS.compare).toBeTruthy();
    expect(SheetHost).toBeTruthy();
  });
  it("the compare sheet offers another run to compare with", async () => {
    wrap(<>{RUN_SHEETS.compare.render({ run: id(499) })}</>);
    expect(await screen.findByRole("button", { name: "Compare" }, { timeout: 5000 })).toBeTruthy();
  });
});
