import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAcademyAdminFixture } from "@/lib/api/v2/fixtures/academy-admin";
import { Academy } from "./Academy";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const go = (qs: string) => window.history.replaceState(null, "", `/admin/academy?fixture=1${qs}`);
beforeEach(() => { resetAcademyAdminFixture(); go(""); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Academy /></ToastHost></AletheiaProvider>);
const tab = async (name: string) => { fireEvent.click(await screen.findByRole("tab", { name })); };

describe("Academy admin", () => {
  it("a view_audit-only user sees no write controls", async () => {
    go("&role=auditor");
    mount();
    await screen.findByText(/users shown/);
    expect(screen.queryByRole("button", { name: "Remind overdue" })).toBeNull();
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeTruthy();
    await tab("Assignments");
    await screen.findByText("Default path by role");
    expect(screen.queryByRole("button", { name: "New assignment" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    await tab("Reminders");
    await screen.findByText("Reminder log");
    expect(screen.queryByRole("button", { name: "Send reminders" })).toBeNull();
  });

  it("creates and removes an assignment", async () => {
    mount();
    await tab("Assignments");
    const before = (await screen.findAllByRole("button", { name: "Remove" })).length;
    fireEvent.click(screen.getByRole("button", { name: "New assignment" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.change(within(sheet).getByLabelText("Course"), { target: { value: "OBJ-310" } });
    fireEvent.change(within(sheet).getByLabelText("Role"), { target: { value: "analyst" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Create assignment" }));
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Remove" })).toHaveLength(before + 1));
    fireEvent.click(screen.getAllByRole("button", { name: "Remove" })[before]);
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Remove" })).toHaveLength(before));
  });

  it("sending reminders shows sent and skipped counts", async () => {
    mount();
    await tab("Reminders");
    fireEvent.click(await screen.findByRole("button", { name: "Send reminders" }));
    expect(await screen.findByText(/\d+ reminders sent, \d+ skipped/)).toBeTruthy();
  });
});
