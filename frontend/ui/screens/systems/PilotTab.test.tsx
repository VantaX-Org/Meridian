import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as pilot from "@/lib/api/v2/pilot";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { PilotTab } from "./PilotTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><PilotTab id={ID} /></ToastHost></AletheiaProvider>);

describe("PilotTab", () => {
  it("shows the scorecard and opens the known issues upload", async () => {
    mount();
    expect(await screen.findByText("Pilot scorecard")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Upload known issues" }));
    expect(await screen.findByText("Drop a CSV of the problems you already know.")).toBeTruthy();
  });

  it("says when no check needs tuning", async () => {
    vi.spyOn(pilot, "getRuleTuning").mockResolvedValue({ target_precision: 0.9, proposals: [] });
    mount();
    expect(await screen.findByText("No checks need tuning.")).toBeTruthy();
  });

  it("falls back to the empty states when the reads fail", async () => {
    vi.spyOn(pilot, "getScorecard").mockRejectedValue(new Error("down"));
    vi.spyOn(pilot, "getRuleTuning").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("No scorecard yet")).toBeTruthy();
    expect(await screen.findByText("No tuning proposals")).toBeTruthy();
  });

  it("explains why upload is off without the permission", async () => {
    window.history.replaceState(null, "", "/s?fixture=1&role=viewer");
    mount();
    const btn = (await screen.findByRole("button", { name: "Upload known issues" })) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.title).toBeTruthy();
  });
});
