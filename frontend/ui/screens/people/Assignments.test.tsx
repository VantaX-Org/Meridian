import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as roles from "@/lib/api/v2/roles";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { Assignments } from "./Assignments";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetRolesFixture(); window.history.replaceState(null, "", "/people/assignments?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Assignments /></ToastHost></AletheiaProvider>);

describe("Assignments", () => {
  it("previews the template as a dry run", async () => {
    const apply = vi.spyOn(roles, "applyTemplate");
    mount();
    expect(await screen.findByText("Open gaps")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Preview the template" }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith(true));
    expect(await screen.findByRole("button", { name: "Apply the template" })).toBeTruthy();
  });

  it("says when there are no gaps, assignments or template", async () => {
    vi.spyOn(roles, "getTemplateGaps").mockResolvedValue({ objects: 0, gaps: [] } as unknown as Awaited<ReturnType<typeof roles.getTemplateGaps>>);
    vi.spyOn(roles, "getStewardAssignments").mockResolvedValue({ assignments: [] } as unknown as Awaited<ReturnType<typeof roles.getStewardAssignments>>);
    const tpl = await roles.getTemplate();
    vi.spyOn(roles, "getTemplate").mockResolvedValue({ ...tpl, template: { ...tpl.template, objects: {} } });
    mount();
    expect(await screen.findByText("No gaps")).toBeTruthy();
    expect(await screen.findByText("No steward assignments")).toBeTruthy();
    expect(await screen.findByText("No template saved")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(roles, "getTemplateGaps").mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});
