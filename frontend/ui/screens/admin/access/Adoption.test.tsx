import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider } from "@/ui/kit";
import { adminFixtureResponse } from "@/lib/api/v2/fixtures/admin";
import type { UserAdoption } from "@/lib/api/v2/admin";
import { Adoption, statusText } from "./Adoption";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

beforeEach(() => { window.history.replaceState(null, "", "/admin/adoption?fixture=1"); });
const mount = () => renderWithQuery(<AletheiaProvider><Adoption /></AletheiaProvider>);

describe("user adoption fixture", () => {
  it("covers all three statuses and counts lessons against the total", () => {
    const a = adminFixtureResponse("/users/adoption", {}) as UserAdoption;
    expect(new Set(a.users.map((u) => u.status))).toEqual(new Set(["never", "pending", "done"]));
    for (const u of a.users) {
      expect(u.lessons_done + u.lessons_not_done.length).toBe(a.lessons_total);
      if (u.status === "never") expect(u.last_login).toBeNull();
    }
  });
});

describe("Adoption", () => {
  it("lists people with a lessons bar and a status chip, and filters by status", async () => {
    mount();
    expect(await screen.findAllByText(statusText("done"))).not.toHaveLength(0);
    expect(screen.getAllByRole("progressbar").length).toBeGreaterThan(0);
    const rowsBefore = screen.getAllByRole("row").length;
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "never" } });
    const rowsAfter = screen.getAllByRole("row").length;
    expect(rowsAfter).toBeLessThan(rowsBefore);
    expect(screen.getByRole("button", { name: "Export CSV" }).getAttribute("title")).toBe("Download the rows shown as a CSV file");
  });

  it("opens a sheet listing the lessons a person has not done", async () => {
    mount();
    await screen.findAllByText(statusText("pending"));
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "pending" } });
    const user = screen.getAllByRole("button").find((b) => b.getAttribute("title")?.startsWith("Show the lessons"));
    fireEvent.click(user!);
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText(/Lessons not done \(\d+\)/)).toBeTruthy();
  });
});
