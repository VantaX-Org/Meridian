import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as issues from "@/lib/api/v2/issues";
import { IssuesScreen } from "./IssuesScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/issues", async (orig) => ({ ...(await orig<typeof issues>()), getIssues: vi.fn(), bulkIssues: vi.fn() }));

const real = await vi.importActual<typeof issues>("@/lib/api/v2/issues");

beforeEach(() => {
  stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/issues?fixture=1");
  vi.mocked(issues.getIssues).mockReset().mockImplementation(real.getIssues);
  vi.mocked(issues.bulkIssues).mockReset().mockResolvedValue({} as Awaited<ReturnType<typeof issues.bulkIssues>>);
});

const show = () => renderWithQuery(<AletheiaProvider><IssuesScreen /></AletheiaProvider>);

describe("IssuesScreen", () => {
  it("lists the issues and resolves the picked one", async () => {
    show();
    const table = await screen.findByRole("group", { name: "Issues" });
    const row = within(table).getAllByRole("row").find((r) => r.hasAttribute("aria-rowindex") && r.getAttribute("aria-rowindex") !== "1");
    fireEvent.click(row!);
    fireEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(issues.bulkIssues).toHaveBeenCalledWith(expect.objectContaining({ status: "resolved", ids: [expect.any(String)] })));
  });

  it("does nothing in bulk when no issue is picked", async () => {
    show();
    await screen.findByRole("group", { name: "Issues" });
    fireEvent.click(screen.getByRole("button", { name: "Start work" }));
    expect(issues.bulkIssues).not.toHaveBeenCalled();
  });

  it("says when no issue matches", async () => {
    const d = await real.getIssues({});
    vi.mocked(issues.getIssues).mockResolvedValueOnce({ ...d, items: [], total: 0 });
    show();
    expect(await screen.findByText("No issues match")).toBeTruthy();
    expect(screen.getByText("Pick an issue")).toBeTruthy();
  });

  it("shows an error and retries", async () => {
    vi.mocked(issues.getIssues).mockRejectedValueOnce(new Error("down"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Issues" })).toBeTruthy();
  });
});
