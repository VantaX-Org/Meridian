import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Waves } from "./Waves";
import { Pairs } from "./Pairs";
import { MigrationRuns } from "./MigrationRuns";
import { Templates } from "./Templates";
import { DryRun } from "@/ui/screens/rules/DryRun";
import { FindingsBoard } from "@/ui/screens/work/FindingsBoard";
import { ObjectModeSwitch } from "@/ui/screens/object/ObjectModeSwitch";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
const as = (role: string) => window.history.replaceState(null, "", `/load?fixture=1&role=${role}`);
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());
const mount = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);
const btn = async (name: string) => (await screen.findByRole("button", { name })) as HTMLButtonElement;

// A viewer holds none of analyse, export or manage_rules, so every create/run control is off and says why.
describe("create and run controls follow the viewer's permissions", () => {
  it.each([
    ["New wave", <Waves key="w" />],
    ["New pair", <Pairs key="p" />],
    ["Start a run", <MigrationRuns key="r" />],
    ["Upload a template", <Templates key="t" />],
  ])("%s is disabled for a viewer and enabled for a programme lead", async (name, ui) => {
    as("viewer");
    const v = mount(ui);
    expect((await btn(name)).disabled).toBe(true);
    expect((await screen.findAllByRole("status")).some((n) => n.textContent === "Your role cannot do this.")).toBe(true);
    v.unmount();
    as("programme_lead");
    mount(ui);
    expect((await btn(name)).disabled).toBe(false);
  });

  it("a viewer gets no More actions menu on a pair, a programme lead does", async () => {
    as("viewer");
    const v = mount(<Pairs />);
    await btn("Run comparison");
    expect(screen.queryByRole("button", { name: "More actions" })).toBeNull();
    v.unmount();
    as("programme_lead");
    mount(<Pairs />);
    expect((await screen.findAllByRole("button", { name: "More actions" })).length).toBeGreaterThan(0);
  });

  it("the rule drafting and impact buttons are disabled for a viewer", async () => {
    as("viewer");
    mount(<DryRun />);
    expect((await btn("Draft the rule")).disabled).toBe(true);
    expect((await btn("Save as draft")).disabled).toBe(true);
    expect((await btn("Check the impact")).disabled).toBe(true);
  });

  it("the Auto mode switch is disabled for a viewer", async () => {
    as("viewer");
    mount(<ObjectModeSwitch module="material" label="Material" />);
    expect(((await screen.findByRole("radio", { name: "Auto" })) as HTMLButtonElement).disabled).toBe(true);
  });

  it("the findings board offers no accept control to a viewer", async () => {
    as("viewer");
    mount(<FindingsBoard />);
    expect((await screen.findAllByRole("status")).some((n) => n.textContent === "Your role cannot do this.")).toBe(true);
    const accept = await screen.findAllByRole("button", { name: /^Accept / });
    expect(accept.every((b) => (b as HTMLButtonElement).disabled)).toBe(true);
  });
});
