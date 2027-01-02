import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as runs from "@/lib/api/v2/runs";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { OLD_TABS, System } from "./System";
import { SystemSection } from "./SystemSection";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = (id = ID) => renderWithQuery(<AletheiaProvider><ToastHost><System id={id} /></ToastHost></AletheiaProvider>);

describe("System", () => {
  it("shows the system and tests its connection", async () => {
    const test = vi.spyOn(runs, "testSystemConnection");
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(test).toHaveBeenCalledWith(ID));
  });

  it("says when the system does not exist", async () => {
    mount("no-such-system");
    expect(await screen.findByText("System not found")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(runs, "getSystemsExtended").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("This system could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });

  it("has four tabs in the order of the job, and arrow keys move between them", async () => {
    mount();
    const tabs = await screen.findAllByRole("tab");
    expect(tabs.map((x) => x.textContent)).toEqual(["Connection", "Extractions", "Configuration", "Checks and pilot"]);
    const ext = screen.getByRole("tab", { name: "Extractions" });
    expect(ext.getAttribute("aria-selected")).toBe("true");
    const panel = screen.getByRole("tabpanel", { name: "Extractions" });
    expect(ext.getAttribute("aria-controls")).toBe(panel.id);
    ext.focus();
    fireEvent.keyDown(ext, { key: "ArrowRight" });
    const cfg = await screen.findByRole("tab", { name: "Configuration", selected: true });
    expect(document.activeElement).toBe(cfg);
    expect(screen.getByRole("tabpanel", { name: "Configuration" })).toBeTruthy();
    fireEvent.keyDown(cfg, { key: "End" });
    expect(await screen.findByRole("tab", { name: "Checks and pilot", selected: true })).toBe(document.activeElement);
    fireEvent.keyDown(document.activeElement as Element, { key: "ArrowRight" });
    expect(await screen.findByRole("tab", { name: "Connection", selected: true })).toBe(document.activeElement);
  });

  it("shows each former tab as a section with an h2 under the page h1, card titles one level down", async () => {
    window.history.replaceState(null, "", "/s?fixture=1&tab=config");
    mount();
    const panel = await screen.findByRole("tabpanel", { name: "Configuration" });
    const h2 = within(panel).getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(h2).toEqual(["Customising", "Source design", "Custom objects"]);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(within(panel).getAllByRole("heading", { level: 3 }).length).toBeGreaterThan(0);
  });

  it.each(Object.entries(OLD_TABS))("opens an old ?tab=%s link on the tab that holds it and focuses its section", async (old, now) => {
    window.history.replaceState(null, "", `/s?fixture=1&tab=${old}`);
    mount();
    const label = { connection: "Connection", config: "Configuration", pilot: "Checks and pilot", extractions: "Extractions" }[now];
    expect((await screen.findByRole("tab", { name: label })).getAttribute("aria-selected")).toBe("true");
    await waitFor(() => expect(document.activeElement?.id).toBe(`system-section-${old}`));
  });

  it("keeps the other sections when one section fails to render", () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const Boom = () => { throw new Error("boom"); };
    renderWithQuery(<><SystemSection id="a" title="First"><Boom /></SystemSection><SystemSection id="b" title="Second"><p>still here</p></SystemSection></>);
    expect(screen.getByText("This section could not be shown")).toBeTruthy();
    expect(screen.getByText("still here")).toBeTruthy();
    quiet.mockRestore();
  });
});
