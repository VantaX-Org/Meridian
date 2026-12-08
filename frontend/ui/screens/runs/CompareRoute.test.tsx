import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { AletheiaProvider } from "@/ui/kit";
import { CompareRoute } from "./CompareRoute";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const h = vi.hoisted(() => ({ page: { isLoading: false, isError: false, data: { versions: [] as unknown[] }, refetch: vi.fn() } }));
vi.mock("@/lib/api/next/runs", async (orig) => ({ ...(await orig<typeof import("@/lib/api/next/runs")>()), useRunsPage: () => h.page }));
const mount = () => render(<AletheiaProvider><CompareRoute a={null} b={null} /></AletheiaProvider>);

describe("CompareRoute", () => {
  it("says a comparison needs two runs and links to the runs", () => {
    mount();
    expect(screen.getByText("Fewer than two runs")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open runs" }).getAttribute("title")).toBe("Open every run");
  });
  it("shows the error with a retry", () => {
    h.page = { isLoading: false, isError: true, data: { versions: [] }, refetch: vi.fn() };
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(h.page.refetch).toHaveBeenCalled();
  });
});
