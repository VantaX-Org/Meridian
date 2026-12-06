import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider } from "@/ui/kit";
import { Admin, AdminSectionScreen } from "./Admin";
import { SECTIONS, isSection } from "./sections";
import { isLastAdmin, removeBlock } from "./common";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

beforeEach(() => {
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/admin?fixture=1");
});

describe("admin sections", () => {
  it("registers every 11a section with a label, lead and permission", () => {
    for (const slug of ["users", "roles", "apikeys", "signin", "settings", "scoring", "notify", "webhooks", "llm", "licence"]) {
      expect(isSection(slug)).toBe(true);
      const s = SECTIONS[slug];
      expect(s.label()).not.toBe("");
      expect(s.lead()).not.toBe("");
      expect(s.needs.length).toBeGreaterThan(0);
    }
    expect(isSection("nope")).toBe(false);
    expect(isSection("constructor")).toBe(false);
  });

  it("lists the sections in fixture mode", async () => {
    renderWithQuery(<AletheiaProvider><Admin /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1, name: "Administration" })).toBeTruthy();
    expect(screen.getByRole("link", { name: /Users/ }).getAttribute("href")).toBe("/admin/users?fixture=1");
  });

  it("answers an unknown section with an empty state", () => {
    renderWithQuery(<AletheiaProvider><AdminSectionScreen slug="nope" /></AletheiaProvider>);
    expect(screen.getByText("There is no such section")).toBeTruthy();
  });
});

describe("removeBlock", () => {
  const admin = { id: "a", role: "admin", is_active: true } as never;
  const other = { id: "b", role: "viewer", is_active: true } as never;
  it("never leaves the tenant without an active administrator", () => {
    expect(isLastAdmin(admin, [admin, other])).toBe(true);
    expect(removeBlock(admin, [admin, other], null)).toBe("last-admin");
    expect(removeBlock(other, [admin, other], null)).toBeNull();
  });
});

describe("me", () => {
  it("shows delivery codes as words, never the raw code", async () => {
    window.history.replaceState(null, "", "/me?fixture=1");
    const { Me } = await import("./Me");
    renderWithQuery(<AletheiaProvider><Me /></AletheiaProvider>);
    expect(await screen.findByText("No mail server set up")).toBeTruthy();
    expect(screen.queryByText("no_backend")).toBeNull();
    expect(screen.getByText("Test (In app)")).toBeTruthy();
  });

  it("turns one event subscription off and saves it", async () => {
    window.history.replaceState(null, "", "/me?fixture=1");
    const { Me } = await import("./Me");
    renderWithQuery(<AletheiaProvider><Me /></AletheiaProvider>);
    const sw = await screen.findByRole("switch", { name: "Someone mentions you in a comment" });
    expect((sw as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText("mention")).toBeTruthy();
    fireEvent.click(sw);
    await waitFor(() => expect((screen.getByRole("switch", { name: "Someone mentions you in a comment" }) as HTMLInputElement).checked).toBe(false));
  });
});
