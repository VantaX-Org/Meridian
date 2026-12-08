import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { Llm } from "./Llm";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const mode = vi.hoisted(() => ({ v: "fixture" as "fixture" | "empty" | "error" }));
vi.mock("../common", async (orig) => {
  const m = await orig<typeof import("../common")>();
  const refetch = () => Promise.resolve();
  return {
    ...m,
    useLlm: () => {
      const real = m.useLlm();
      if (mode.v === "error") return { ...real, config: { isLoading: false, isError: true, data: undefined, refetch } };
      if (mode.v === "empty") return { ...real, config: { isLoading: false, isError: false, data: null, refetch } };
      return real;
    },
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); mode.v = "fixture"; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Llm /></ToastHost></AletheiaProvider>);

describe("Llm", () => {
  it("shows the configured model", async () => {
    mount();
    expect((await screen.findAllByText(/llama3\.2:3b/)).length).toBeGreaterThan(0);
  });

  it("shows the empty state", async () => {
    mode.v = "empty";
    mount();
    expect(await screen.findByText("No language model is configured")).toBeTruthy();
  });

  it("shows the error state with a retry", async () => {
    mode.v = "error";
    const spy = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    mount();
    expect(await screen.findByText("Language model could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(spy).toHaveBeenCalledWith({ queryKey: ["v2", "admin"] });
  });

  it("saves the model settings", async () => {
    mount();
    await screen.findAllByText(/llama3\.2:3b/);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Language model saved.")).toBeTruthy();
  });
});
