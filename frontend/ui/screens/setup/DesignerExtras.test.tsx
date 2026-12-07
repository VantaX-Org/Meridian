import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { getModel, listModels } from "@/lib/api/v2/designer";
import { DesignerExports, DqOverlay, ModelSettings } from "./DesignerExtras";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/setup?fixture=1"); });
afterEach(() => undo());

const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);
const open = async () => getModel((await listModels())[0].id);

describe("designer extras", () => {
  it("offers the reference exports with a tooltip", () => {
    wrap(<DesignerExports model={null} />);
    expect(screen.getByRole("button", { name: "Export" }).getAttribute("title")).toBeTruthy();
  });

  it("saves a new name and status", async () => {
    const m = await open();
    const onSaved = vi.fn();
    wrap(<ModelSettings model={m} onSaved={onSaved} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Demo order to cash" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("colours the steps by the chosen run", async () => {
    const m = await open();
    wrap(<DqOverlay model={m} runId="" runs={[{ value: "v-0001", label: "Run 1" }]} />);
    expect(screen.getByLabelText("Run")).toBeTruthy();
    expect(await screen.findByText("Data quality on each step")).toBeTruthy();
  });
});
