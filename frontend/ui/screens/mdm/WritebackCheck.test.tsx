import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { WritebackCheck } from "./WritebackCheck";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/mdm/golden/gr-0?fixture=1"); });
afterEach(() => undo());

describe("WritebackCheck", () => {
  it("runs the read-only check and lists each target with its BAPI and writable fields", async () => {
    renderWithQuery(<WritebackCheck id="gr-0" />);
    const btn = screen.getByRole("button", { name: "Check write-back" });
    expect(btn.getAttribute("title")).toBe("Check this golden record against every target system without writing");
    fireEvent.click(btn);
    expect(await screen.findByRole("group", { name: "Write-back targets" })).toBeTruthy();
    expect(screen.getByText("BAPI_MATERIAL_SAVEDATA")).toBeTruthy();
    expect(screen.getByText("BAPI call")).toBeTruthy();
    expect(screen.getByText("Switched on")).toBeTruthy();
  });

  it("disables the check for a viewer and says why", () => {
    window.history.replaceState(null, "", "/mdm/golden/gr-0?fixture=1&role=viewer");
    renderWithQuery(<WritebackCheck id="gr-0" />);
    const btn = screen.getByRole("button", { name: "Check write-back" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.getAttribute("title")).not.toBe("Check this golden record against every target system without writing");
  });
});
