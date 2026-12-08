import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider } from "@/ui/kit";
import { AletheiaPage } from "./AletheiaPage";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "ok" as "ok" | "fail" | "slow" | "denied", calls: 0, sug: [] as string[], ask: vi.fn() }));
vi.mock("@/lib/api/v2/run-ops", async (orig) => ({
  ...(await orig<object>()),
  getObjectsMonitor: vi.fn(async () => {
    s.calls += 1;
    if (s.mode === "slow") return new Promise(() => undefined);
    if (s.mode === "fail") throw new Error("boom");
    if (s.mode === "denied") { const { AxiosError } = await import("axios"); throw Object.assign(new AxiosError("denied"), { response: { status: 403 } }); }
    return { objects: [{ module: "material_master" }, { module: "sd_customer_master" }] };
  }),
}));
vi.mock("@/lib/api/v2/assistant", async (orig) => ({ ...(await orig<object>()), getSuggestions: vi.fn(async () => s.sug) }));
vi.mock("@/ui/kit", async (orig) => {
  const real = await orig<typeof import("@/ui/kit")>();
  return { ...real, useAletheia: () => ({ ...real.useAletheia(), thread: [], ask: s.ask }) };
});

const wrap = () => renderWithQuery(<AletheiaProvider><AletheiaPage /></AletheiaProvider>);
beforeEach(() => { s.calls = 0; s.sug = []; s.ask.mockClear(); window.history.replaceState(null, "", "/insights/aletheia"); });

describe("AletheiaPage", () => {
  it("offers the scope picker and empty conversation and canvas", async () => {
    s.mode = "ok";
    wrap();
    const pick = await screen.findByLabelText("Object to ask about");
    expect(pick.textContent).toContain("material_master");
    expect(screen.getByText("Nothing asked yet")).toBeTruthy();
    expect(screen.getByText("No chart yet")).toBeTruthy();
  });

  it("falls back to built-in suggestions and asks one on click", async () => {
    s.mode = "ok";
    wrap();
    const chip = await screen.findByText("Which rule fails the most records?");
    expect(chip.getAttribute("title")).toBe("Ask this question");
    fireEvent.click(chip);
    expect(s.ask).toHaveBeenCalledWith("Which rule fails the most records?");
  });

  it("keeps Ask disabled with a reason until a question is typed, then sends it", async () => {
    s.mode = "ok";
    wrap();
    const ask = await screen.findByRole("button", { name: "Ask" });
    expect(ask.hasAttribute("disabled")).toBe(true);
    expect(ask.getAttribute("title")).toBe("Type a question first.");
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Why?" } });
    expect(ask.getAttribute("title")).toBe("Send the question to Aletheia");
    fireEvent.click(ask);
    expect(s.ask).toHaveBeenCalledWith("Why?");
  });

  it("shows loading, an error whose retry reads again, and the denied state", async () => {
    s.mode = "slow";
    const first = wrap();
    expect(screen.getByLabelText("Loading objects")).toBeTruthy();
    first.unmount();
    s.mode = "fail";
    const second = wrap();
    expect(await screen.findByText("The objects could not be loaded")).toBeTruthy();
    const before = s.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
    second.unmount();
    s.mode = "denied";
    wrap();
    await waitFor(() => expect(screen.queryByLabelText("Object to ask about")).toBeNull());
    await waitFor(() => expect(screen.queryByText("Nothing asked yet")).toBeNull());
  });
});
