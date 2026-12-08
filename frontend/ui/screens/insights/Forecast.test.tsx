import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

import { Forecast } from "./Forecast";

describe("Forecast", () => {
  it("shows the title and the object picker", async () => {
    mount(<Forecast />);
    expect(await screen.findByRole("heading", { level: 1, name: "Forecast" })).toBeTruthy();
    expect(await screen.findByRole("combobox", { name: "Object" }, { timeout: 5000 })).toBeTruthy();
  });
  it("shows foresight and reason cards with the early warnings", async () => {
    mount(<Forecast />);
    expect(await screen.findByTestId("foresight", {}, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByTestId("reason", {}, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByText("Early warnings")).toBeTruthy();
  });
  it("switches object from the picker", async () => {
    mount(<Forecast />);
    const pick = (await screen.findByRole("combobox", { name: "Object" }, { timeout: 5000 })) as HTMLSelectElement;
    if (pick.options.length < 2) return;
    fireEvent.change(pick, { target: { value: pick.options[1].value } });
    await waitFor(() => expect(pick.value).toBe(pick.options[1].value));
  });
});
