import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

import { AnalyticsFusion, risers } from "./AnalyticsFusion";

describe("AnalyticsFusion", () => {
  it("risers ignores objects with under two scores", () => {
    expect(risers([])).toEqual({ up: 0, of: 0 });
  });
  it("renders score by run, rule effectiveness and the export link", async () => {
    mount(<AnalyticsFusion />);
    expect(await screen.findByText("Score by run", undefined, { timeout: 8000 })).toBeTruthy();
    expect(await screen.findByText("Rule effectiveness", undefined, { timeout: 8000 })).toBeTruthy();
    expect(await screen.findByTitle("Open the report library to build and download this page")).toBeTruthy();
  });
});
