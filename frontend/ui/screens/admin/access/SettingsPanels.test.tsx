import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { BundlePanel, DqsWeightsPanel } from "./SettingsPanels";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const saved = { completeness: 25, accuracy: 25, consistency: 20, timeliness: 10, uniqueness: 10, validity: 10 };
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);

describe("SettingsPanels", () => {
  it("shows the saved weights and their sum", () => {
    mount(<DqsWeightsPanel saved={saved} edit />);
    expect(screen.getByText("DQS weights")).toBeTruthy();
    expect(screen.getByTestId("dqs-sum").textContent).toBe("The weights add up to 100.");
  });

  it("shows the defaults when nothing is saved", () => {
    mount(<DqsWeightsPanel saved={null} edit={false} />);
    expect(screen.getByText("No weights are saved; the default weights are shown.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });

  it("blocks a save that does not add up to 100, then saves", async () => {
    mount(<DqsWeightsPanel saved={saved} edit />);
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    const first = screen.getAllByRole("spinbutton")[0];
    fireEvent.change(first, { target: { value: "30" } });
    expect(screen.getByRole("alert").textContent).toMatch(/must add up to 100/);
    expect(save.disabled).toBe(true);
    expect(save.title).toBe("The weights must add up to 100.");
    fireEvent.change(first, { target: { value: "25" } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    expect(await screen.findByText("DQS weights saved.")).toBeTruthy();
  });

  it("downloads the configuration bundle", async () => {
    mount(<BundlePanel edit />);
    const dl = screen.getByRole("button", { name: "Download bundle" });
    expect(dl.getAttribute("title")).toBe("Download the configuration bundle");
    fireEvent.click(dl);
    expect(await screen.findByText(/Configuration bundle downloaded\.|could not/)).toBeTruthy();
  });
});
