import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Systems } from "./Systems";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
const open = (path: string) => window.history.replaceState(null, "", path);
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

describe("D-Systems cards", () => {
  it("shows one card per system with type, host, client and role", async () => {
    open("/s?fixture=1");
    const { container } = renderWithQuery(<AletheiaProvider><Systems /></AletheiaProvider>);
    await screen.findByRole("heading", { level: 1, name: "Systems" });
    const cards = await vi.waitFor(() => {
      const c = container.querySelectorAll("article.mx-syscard");
      expect(c.length).toBeGreaterThan(0);
      return c;
    });
    const first = cards[0] as HTMLElement;
    for (const label of ["Type", "Host", "Client", "Role"]) expect(within(first).getByText(label)).toBeTruthy();
  });

  it("runs a connection test and shows the result on the card", async () => {
    open("/s?fixture=1");
    const { container } = renderWithQuery(<AletheiaProvider><Systems /></AletheiaProvider>);
    await vi.waitFor(() => expect(container.querySelector("article.mx-syscard")).toBeTruthy());
    const card = container.querySelector("article.mx-syscard") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "More actions" }));
    fireEvent.click(within(card).getByRole("menuitem", { name: /Test connection/ }));
    await vi.waitFor(() => expect(card.querySelector("p[role='status']")?.textContent).toBeTruthy());
  });

  it("opens the modules and runs sheet with a module table", async () => {
    open("/s?fixture=1");
    const { container } = renderWithQuery(<AletheiaProvider><Systems /></AletheiaProvider>);
    await vi.waitFor(() => expect(container.querySelector("article.mx-syscard")).toBeTruthy());
    const card = container.querySelector("article.mx-syscard") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "More actions" }));
    fireEvent.click(within(card).getByRole("menuitem", { name: "Modules and runs" }));
    expect(await screen.findByRole("button", { name: "Run health check" })).toBeTruthy();
    expect(await screen.findByText("Recent scheduled runs")).toBeTruthy();
  });

  it("hides the paired-target toggle and sync for a viewer", async () => {
    open("/s?fixture=1&role=viewer");
    const { container } = renderWithQuery(<AletheiaProvider><Systems /></AletheiaProvider>);
    await vi.waitFor(() => expect(container.querySelector("article.mx-syscard")).toBeTruthy());
    expect(screen.queryByText("Target of a paired move")).toBeNull();
    expect(screen.queryByRole("button", { name: "Sync now" })).toBeNull();
  });
});
