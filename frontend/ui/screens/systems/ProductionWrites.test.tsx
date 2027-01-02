import type React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { GATE_PRODUCTION, GATE_PRODUCTION_NOT_OPENED, productionRefusal } from "@/lib/api/v2/sys";
import { Systems } from "./Systems";
import { System } from "./System";
import { ProductionRefusal } from "./ProductionWrites";
import { SendRefusal } from "@/ui/screens/work/BatchSend";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ECC = "a1b2c3d4-0001-4000-8000-000000000001";
const SF = "a1b2c3d4-0003-4000-8000-000000000003";
let undo: () => void = () => undefined;
const open = (path: string) => window.history.replaceState(null, "", path);
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.sessionStorage.clear(); });
afterEach(() => undo());

const card = async (container: HTMLElement, name: string): Promise<HTMLElement> =>
  vi.waitFor(() => {
    const c = container.querySelector(`article.mx-syscard[aria-label="${name}"]`);
    expect(c).toBeTruthy();
    return c as HTMLElement;
  });
const host = (node: React.ReactNode) => <ToastHost><AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close">{node}</SheetHost></AletheiaProvider></ToastHost>;
const mountList = () => renderWithQuery(host(<Systems />));

describe("production writes on the Systems screen", () => {
  it("shows the state and who opened it on a production card, and nothing on a quality system", async () => {
    open("/s?fixture=1");
    const { container } = mountList();
    const ecc = await card(container, "ECC production");
    const group = within(ecc).getByRole("group", { name: "Production writes" });
    expect(within(group).getByText("Open to writes", { selector: ".mx-badge *, .mx-badge" })).toBeTruthy();
    await vi.waitFor(() => expect(group.textContent).toMatch(/Opened by admin@example\.test on/));
    const sf = await card(container, "SuccessFactors");
    await vi.waitFor(() => expect(sf.textContent).toMatch(/Never opened\. Meridian writes nothing to this system\./));
    const qas = await card(container, "S/4HANA sandbox");
    expect(within(qas).queryByRole("group", { name: "Production writes" })).toBeNull();
  });

  it("opens a closed production system only after the acknowledgement, and says what it allows and voids", async () => {
    open("/s?fixture=1");
    const { container } = mountList();
    const sf = await card(container, "SuccessFactors");
    fireEvent.click(await within(sf).findByRole("button", { name: "Open to writes" }));
    const sheet = await screen.findByRole("group", { name: "Open SuccessFactors to writes?" });
    for (const line of ["Golden record write-back", "Change requests saved in SAP", "The SuccessFactors move into this instance, and its undo", "What stays refused"]) {
      expect(within(sheet).getByText(line)).toBeTruthy();
    }
    expect(sheet.textContent).toMatch(/Every approval given before for writes to SuccessFactors becomes void/);
    const go = within(sheet).getByRole("button", { name: "Open to writes" }) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.click(within(sheet).getByRole("checkbox", { name: "I understand that earlier approvals for this system become void." }));
    expect(go.disabled).toBe(false);
    fireEvent.click(go);
    expect(await screen.findByText("SuccessFactors is open to writes from Meridian.")).toBeTruthy();
    await vi.waitFor(() => expect(within(sf).getByRole("group", { name: "Production writes" }).textContent).toMatch(/Opened by admin@example\.test/));
    expect(within(sf).getByRole("button", { name: "Close to writes" })).toBeTruthy();
  });

  it("gives a viewer the state but no button", async () => {
    open("/s?fixture=1&role=viewer");
    const { container } = mountList();
    const sf = await card(container, "SuccessFactors");
    expect(within(sf).queryByRole("button", { name: "Open to writes" })).toBeNull();
    expect(within(sf).getByText("An administrator who manages systems opens it.")).toBeTruthy();
  });

  it("shows the state and the history on the system's detail", async () => {
    open(`/s/${ECC}?fixture=1`);
    renderWithQuery(host(<System id={ECC} />));
    const sec = await screen.findByRole("region", { name: "Production writes" });
    expect(sec.closest("#production-writes")).toBeTruthy();
    const history = await within(sec).findByRole("list", { name: "Openings and closings of ECC production" });
    expect(within(history).getAllByRole("listitem")).toHaveLength(3);
    expect(within(sec).getByRole("button", { name: "Close to writes" })).toBeTruthy();
  });
});

describe("the production writes sheet by deep link", () => {
  it("opens on the system from ?open=production-writes:{id}, ready to close an open system", async () => {
    open(`/s/${ECC}?fixture=1&open=production-writes:${ECC}`);
    renderWithQuery(host(<System id={ECC} />));
    const sheet = await screen.findByRole("group", { name: "Close ECC production to writes?" });
    expect(sheet.textContent).toMatch(/What closing stops/);
    expect(sheet.textContent).toMatch(/opening it again does not bring them back/);
  });

  it("says a quality system needs no opening", async () => {
    open(`/s?fixture=1&open=production-writes:a1b2c3d4-0002-4000-8000-000000000002`);
    mountList();
    expect(await screen.findByText("S/4HANA sandbox is not a production system")).toBeTruthy();
  });

  it("tells a viewer who may open it instead of offering the button", async () => {
    open(`/s?fixture=1&role=viewer&open=production-writes:${SF}`);
    mountList();
    expect(await screen.findByText("Only a person who manages systems can open or close it.")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });
});

describe("the gate's production refusal", () => {
  it("reads the refusal code from the gate's sentence, wherever it is embedded", () => {
    expect(productionRefusal(GATE_PRODUCTION_NOT_OPENED)).toBe("production_not_opened");
    expect(productionRefusal(`Target ECC: ${GATE_PRODUCTION}`)).toBe("production_refused");
    expect(productionRefusal("Sandbox mode is on: nothing is written to SAP.")).toBeNull();
    expect(productionRefusal(null)).toBeNull();
  });

  it("links an administrator to the control of the target system", async () => {
    open("/work/approvals?fixture=1");
    renderWithQuery(<ProductionRefusal text={GATE_PRODUCTION_NOT_OPENED} systemId={SF} />);
    const note = await screen.findByTestId("production-refusal");
    expect(note.textContent).toMatch(/production_not_opened/);
    expect(within(note).getByRole("link", { name: "Open production writes on Systems" }).getAttribute("href")).toBe(`/s/${SF}?open=production-writes:${SF}&fixture=1`);
  });

  it("tells a viewer whom to ask, and a migration load to pick another target", async () => {
    open("/work/approvals?fixture=1&role=viewer");
    const { unmount } = renderWithQuery(<ProductionRefusal text={GATE_PRODUCTION_NOT_OPENED} />);
    const note = await screen.findByTestId("production-refusal");
    expect(within(note).queryByRole("link")).toBeNull();
    expect(note.textContent).toMatch(/Ask a person who manages systems to open it/);
    unmount();
    renderWithQuery(<ProductionRefusal text={GATE_PRODUCTION} />);
    expect((await screen.findByTestId("production-refusal")).textContent).toMatch(/production_refused.*pick a quality or development system/);
  });

  it("renders nothing for any other reason", () => {
    const { container } = renderWithQuery(<ProductionRefusal text="Another send of this run is running; nothing was sent." />);
    expect(container.querySelector("[data-testid='production-refusal']")).toBeNull();
  });

  it("replaces Send back with the control on a refused batch send", async () => {
    open("/work/approvals?fixture=1");
    renderWithQuery(<ToastHost><SendRefusal error={{ response: { status: 409, data: { detail: GATE_PRODUCTION_NOT_OPENED } } }} batchId="b1" fallback="No" /></ToastHost>);
    const alert = await screen.findByTestId("send-refusal");
    expect(within(alert).getByTestId("production-refusal")).toBeTruthy();
    expect(within(alert).queryByRole("button", { name: "Send back" })).toBeNull();
  });
});
