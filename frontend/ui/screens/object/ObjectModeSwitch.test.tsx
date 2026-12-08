import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetCleaningFixture } from "@/lib/api/v2/fixtures/cleaning";
import { ObjectModeSwitch } from "./ObjectModeSwitch";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/objects/material?fixture=1"); resetCleaningFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ObjectModeSwitch module="material" label="Material" /></ToastHost></AletheiaProvider>);

describe("ObjectModeSwitch", () => {
  it("shows the mode group with Manual selected", async () => {
    mount();
    expect(await screen.findByRole("radiogroup")).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Manual" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("radio", { name: "Auto" }).getAttribute("aria-checked")).toBe("false");
  });

  it("asks before switching to Auto, then switches", async () => {
    mount();
    fireEvent.click(await screen.findByRole("radio", { name: "Auto" }));
    expect(await screen.findByText("Switch Material to Auto?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Switch to Auto" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: "Auto" }).getAttribute("aria-checked")).toBe("true"));
  });

  it("does not switch when cancelled", async () => {
    mount();
    fireEvent.click(await screen.findByRole("radio", { name: "Auto" }));
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("radio", { name: "Manual" }).getAttribute("aria-checked")).toBe("true");
  });
});
