import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { AxiosError, type AxiosResponse } from "axios";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Sec, errText, useAct, type Q } from "./shared";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); });
afterEach(() => undo());

const ok: Q = { isLoading: false, isError: false, refetch: vi.fn() };
const mount = (q: Q[]) => renderWithQuery(<AletheiaProvider><ToastHost><Sec title="Demo section" scope="demo" q={q}><p>Body for Demo Admin</p></Sec></ToastHost></AletheiaProvider>);

function Act({ fn }: { fn: () => Promise<unknown> }) {
  const { run } = useAct("demo");
  return <button onClick={() => void run(fn, "Done for Demo Steward")}>Go</button>;
}

describe("shared admin section", () => {
  it("shows the body once every read is in", () => {
    mount([ok]);
    expect(screen.getByText("Body for Demo Admin")).toBeTruthy();
  });

  it("shows a loading state while a read is pending", () => {
    mount([{ ...ok, isLoading: true }]);
    expect(screen.getByLabelText("Loading Demo section")).toBeTruthy();
    expect(screen.queryByText("Body for Demo Admin")).toBeNull();
  });

  it("shows the error and retries every read", () => {
    const a = vi.fn(); const b = vi.fn();
    mount([{ ...ok, isError: true, error: new Error("boom"), refetch: a }, { ...ok, refetch: b }]);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(a).toHaveBeenCalled();
    expect(b).toHaveBeenCalled();
  });

  it("shows denied, not an error, on a 403", () => {
    const err = new AxiosError("no", "403", undefined, undefined, { status: 403 } as AxiosResponse);
    mount([{ ...ok, isError: true, error: err }]);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.queryByText("Body for Demo Admin")).toBeNull();
  });

  it("toasts the outcome of a write", async () => {
    renderWithQuery(<ToastHost><Act fn={() => Promise.resolve(1)} /></ToastHost>);
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    expect(await screen.findByText("Done for Demo Steward")).toBeTruthy();
  });

  it("toasts a fallback when a write fails without a message", async () => {
    renderWithQuery(<ToastHost><Act fn={() => Promise.reject(new Error(""))} /></ToastHost>);
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    expect(await screen.findByText("The change was not saved.")).toBeTruthy();
    expect(errText(new Error("Demo Approver said no"))).toBe("Demo Approver said no");
  });
});
