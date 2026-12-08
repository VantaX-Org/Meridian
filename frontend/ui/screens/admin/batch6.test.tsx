import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider } from "@/ui/kit";
import { isForbidden } from "@/lib/v2/denied";
import { AletheiaPage } from "@/ui/screens/aletheia/AletheiaPage";
import { Panel } from "./AdminPanels";
import { AuthArt } from "@/ui/kit/AuthArt";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

describe("isForbidden", () => {
  it("is true only for a 403 axios error", () => {
    expect(isForbidden({ isAxiosError: true, response: { status: 403 } })).toBe(true);
    expect(isForbidden({ isAxiosError: true, response: { status: 500 } })).toBe(false);
    expect(isForbidden(new Error("x"))).toBe(false);
  });
});

describe("Panel", () => {
  const base = { title: "Sign-ins" } as const;
  it("shows the denied state on a 403", () => {
    const q = { isLoading: false, isError: true, error: { isAxiosError: true, response: { status: 403 } } } as never;
    renderWithQuery(<Panel {...base} q={q}>body</Panel>);
    expect(screen.queryByText("body")).toBeNull();
  });
  it("shows children when loaded", () => {
    const q = { isLoading: false, isError: false } as never;
    renderWithQuery(<Panel {...base} q={q}>body</Panel>);
    expect(screen.getByText("body")).toBeTruthy();
  });
});

describe("AletheiaPage", () => {
  it("renders the empty thread with prefilled suggestions", async () => {
    window.history.replaceState(null, "", "/insights/aletheia?fixture=1");
    renderWithQuery(<AletheiaProvider><AletheiaPage /></AletheiaProvider>);
    await waitFor(() => expect(screen.getByText("Which rule fails the most records?")).toBeTruthy());
    expect(screen.getByLabelText("Your question")).toBeTruthy();
  });
});

describe("AuthArt", () => {
  it("draws the noon line", () => {
    const { container } = renderWithQuery(<AuthArt />);
    expect(container.textContent).toContain("12 : 00");
  });
});
