import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as api from "@/lib/api/v2/sf-config";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { ConfigTab } from "./ConfigTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = (sf: boolean) => renderWithQuery(<AletheiaProvider><ToastHost><ConfigTab id={ID} sf={sf} /></ToastHost></AletheiaProvider>);
const csv = (name: string) => new File(["RULE_ID\nR1\n"], name, { type: "text/csv" });

describe("SuccessFactors configuration upload", () => {
  it("is offered on a SuccessFactors system only", async () => {
    mount(false);
    expect(await screen.findByText("Configuration intelligence")).toBeTruthy();
    expect(screen.queryByText("Configuration not reachable by API")).toBeNull();
  });

  it("sends every chosen file with its kind", async () => {
    const send = vi.spyOn(api, "uploadSfConfig");
    mount(true);
    const drop = await screen.findByLabelText("Business rules");
    expect(screen.getByText("Columns: RULE_ID, BASE_OBJECT, SCENARIO, BODY")).toBeTruthy();
    const button = screen.getByRole("button", { name: "Upload and check" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);  // nothing chosen yet
    fireEvent.change(drop, { target: { files: [csv("rules.csv")] } });
    fireEvent.click(button);
    await waitFor(() => expect(send).toHaveBeenCalledWith(ID, { rules: expect.any(File) }));
    expect(await screen.findByText("Configuration uploaded. The checks are running.")).toBeTruthy();
  });

  it("names each refused file and what to fix", async () => {
    vi.spyOn(api, "uploadSfConfig").mockRejectedValue({ response: { status: 422, data: { detail: {
      error: "layout", detail: "The columns of some files do not match their kind.",
      files: [{ kind: "event_triggers", file: "triggers.csv", missing: ["EVENT_TYPE"], unknown: ["Rule"] }] } } } });
    mount(true);
    fireEvent.change(await screen.findByLabelText("Business Configuration rule triggers"), { target: { files: [csv("triggers.csv")] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload and check" }));
    expect(await screen.findByText("Missing columns: EVENT_TYPE Columns not in the layout: Rule")).toBeTruthy();
    expect(screen.getByText("The columns of some files do not match their kind.")).toBeTruthy();
  });
});
