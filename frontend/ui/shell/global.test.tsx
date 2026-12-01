import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { ContextSwitcher } from "@/ui/kit/ContextSwitcher";
import { CHORD_MAP, envOf, LocaleClock, SystemSwitcher } from "./global";
import type { SAPSystemExtended } from "@/types/api";

vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

beforeEach(() => { window.localStorage.clear(); window.history.replaceState(null, "", "/?fixture=1"); });
afterEach(() => { window.localStorage.clear(); });

describe("context switcher", () => {
  it("shows the tenant before the system", async () => {
    renderWithQuery(<SystemSwitcher />);
    const btn = await screen.findByRole("button", { name: "Switch system" });
    await vi.waitFor(() => expect(btn.querySelector(".mx-ctx-tenant")?.textContent).toBeTruthy());
    expect(btn.textContent).toMatch(/All systems/);
  });
  it("stays visible with no connected system", () => {
    render(<div className="mx-root"><ContextSwitcher systems={[]} current={null} onSelect={() => undefined} label="Switch" allLabel="All systems" searchLabel="Search" envTitle={() => ""} tenant="Acme" /></div>);
    expect(screen.getByRole("button", { name: "Switch" }).textContent).toBe("AcmeAll systems");
  });
});

describe("environment badge source", () => {
  const sys = (environment: string | null) => ({ environment } as unknown as SAPSystemExtended);
  it("comes only from the system record", () => {
    expect(envOf(sys("PRD"))).toBe("PROD");
    expect(envOf(sys("QAS"))).toBe("QA");
    expect(envOf(sys(null))).toBeNull();
    expect(envOf(null)).toBeNull();
  });
});

describe("locale clock", () => {
  it("shows language and zone in the trigger", async () => {
    window.localStorage.setItem("meridian:prefs", JSON.stringify({ timezone: "Africa/Johannesburg" }));
    renderWithQuery(<LocaleClock />);
    const btn = screen.getByRole("button", { name: "Language, time zone and display" });
    await vi.waitFor(() => expect(btn.querySelector("time")).toBeTruthy());
    expect(btn.textContent).toMatch(/^EN(GMT\+2|SAST)/);
  });
  it("applies a change at once and stores it for the next load", async () => {
    renderWithQuery(<LocaleClock inMenu />);
    act(() => { fireEvent.change(screen.getByLabelText("Density"), { target: { value: "comfortable" } }); });
    act(() => { fireEvent.change(screen.getByLabelText("Time zone"), { target: { value: "Asia/Tokyo" } }); });
    expect(JSON.parse(window.localStorage.getItem("meridian:prefs") ?? "{}")).toMatchObject({ density: "comfortable", timezone: "Asia/Tokyo" });
    expect((screen.getByLabelText("Density") as HTMLSelectElement).value).toBe("comfortable");
  });
});

describe("chords", () => {
  it("match section 3.2", () => {
    expect(CHORD_MAP).toEqual({ h: "/", o: "/o", c: "/work", l: "/load", m: "/monitor", r: "/runs", u: "/rules", k: "/insights", a: "/admin" });
  });
});
