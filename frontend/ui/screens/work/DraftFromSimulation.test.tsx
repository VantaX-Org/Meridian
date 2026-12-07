import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { resetWorkFixture } from "@/lib/api/v2/fixtures";
import { DraftFromSimulation } from "./sheets";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

let undo: () => void = () => undefined;
beforeEach(() => { can.allow = true; resetWorkFixture(); undo = stubLayout(); window.history.replaceState(null, "", "/work?fixture=1"); });
afterEach(() => undo());

describe("DraftFromSimulation", () => {
  it("drafts a batch under a prefilled name after a confirm", async () => {
    renderWithQuery(<ToastHost><DraftFromSimulation id="sim-1" records={18} /></ToastHost>);
    fireEvent.click(screen.getByRole("button", { name: "Draft a batch from these fixes" }));
    const dlg = await screen.findByRole("alertdialog", { name: "Draft a batch from these fixes?" });
    expect(dlg.textContent).toContain("18 records");
    expect((within(dlg).getByRole("textbox") as HTMLInputElement).value).toMatch(/^What-if fixes /);
    fireEvent.click(within(dlg).getByRole("button", { name: "Draft the batch" }));
    expect(await screen.findByText(/^Draft batch B-\d+ holds 18 fixes\.$/)).toBeTruthy();
  });

  it("is off without the apply right", () => {
    can.allow = false;
    renderWithQuery(<ToastHost><DraftFromSimulation id="sim-1" records={18} /></ToastHost>);
    expect((screen.getByRole("button", { name: "Draft a batch from these fixes" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
