import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { getThemeSettings, type ThemeSettings } from "@/lib/api/v2/enterprise";
import { resetEnterpriseFixture } from "@/lib/api/v2/fixtures/enterprise";
import { ThemeEditor } from "./ThemeEditor";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const fail = vi.hoisted(() => ({ on: false }));
vi.mock("@/lib/api/v2/enterprise", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  return { ...m, putThemeSettings: (...a: unknown[]) => (fail.on ? Promise.reject(new Error("Server said no")) : (m.putThemeSettings as (...x: unknown[]) => unknown)(...a)) };
});

let undo: () => void = () => undefined;
beforeEach(() => { fail.on = false; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetEnterpriseFixture(); });
afterEach(() => undo());
const mount = (theme: ThemeSettings) => renderWithQuery(<ToastHost><ThemeEditor theme={theme} /></ToastHost>);

describe("ThemeEditor", () => {
  it("shows the branding fields", async () => {
    mount(await getThemeSettings());
    expect(screen.getByLabelText(/^Product name/)).toBeTruthy();
    expect(screen.getByLabelText(/^Accent/)).toBeTruthy();
  });

  it("offers no removal and asks for a file when there is no logo", async () => {
    mount({ ...(await getThemeSettings()), logo_url: null });
    expect(screen.queryByRole("button", { name: "Remove logo" })).toBeNull();
    expect(screen.getByRole("button", { name: "Upload logo" }).getAttribute("title")).toBe("Choose a file first.");
  });

  it("shows the server error when the save fails", async () => {
    fail.on = true;
    mount(await getThemeSettings());
    fireEvent.click(screen.getByRole("button", { name: "Save branding" }));
    expect(await screen.findByText("Server said no")).toBeTruthy();
  });

  it("saves the branding", async () => {
    mount(await getThemeSettings());
    fireEvent.change(screen.getByLabelText(/^Product name/), { target: { value: "Demo Data" } });
    fireEvent.click(screen.getByRole("button", { name: "Save branding" }));
    expect(await screen.findByText("Branding saved")).toBeTruthy();
  });
});
