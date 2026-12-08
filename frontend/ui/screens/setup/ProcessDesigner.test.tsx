import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { ProcessDesigner } from "./ProcessDesigner";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/setup/process?fixture=1"); });
afterEach(() => undo());

describe("ProcessDesigner", () => {
  it("lists reference processes and models, and refuses a nameless model", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><ProcessDesigner /></ToastHost></AletheiaProvider>);
    expect((await screen.findAllByText("Reference processes")).length).toBeGreaterThan(0);
    expect(screen.getByText("Your process models")).toBeTruthy();
    const create = await screen.findByRole("button", { name: "Create model" });
    expect(create.getAttribute("title")).toBe("Create a model as a copy of the chosen one");
    fireEvent.click(create);
    expect(await screen.findByText("Give the model a name.")).toBeTruthy();
  });
});
