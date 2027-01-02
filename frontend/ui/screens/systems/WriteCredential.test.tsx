import type React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { GATE_NO_STAGING_WRITE, GATE_NO_WRITE_CREDENTIAL, productionRefusal } from "@/lib/api/v2/sys";
import { System } from "./System";
import { ProductionRefusal } from "./ProductionWrites";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ECC = "a1b2c3d4-0001-4000-8000-000000000001";
const SF = "a1b2c3d4-0003-4000-8000-000000000003";
let undo: () => void = () => undefined;
const open = (path: string) => window.history.replaceState(null, "", path);
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.sessionStorage.clear(); });
afterEach(() => undo());
const host = (node: React.ReactNode) => <ToastHost><AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close">{node}</SheetHost></AletheiaProvider></ToastHost>;
const region = () => screen.findByRole("region", { name: "Write credential" });

describe("the write credential on the system's connection tab", () => {
  it("shows the write user and the stored secrets by name, never a value", async () => {
    open(`/s/${ECC}?fixture=1&tab=connection`);
    renderWithQuery(host(<System id={ECC} />));
    const sec = await region();
    expect(sec.closest("#write-credential")).toBeTruthy();
    await vi.waitFor(() => expect(sec.textContent).toMatch(/MERIDIAN_WRITE/));
    expect(within(sec).getByText("Set", { selector: ".mx-badge *, .mx-badge" })).toBeTruthy();
    expect(sec.textContent).toMatch(/Password/);
    expect(within(sec).getByRole("button", { name: "Test sign-on" })).toBeTruthy();
  });

  it("says every live write is refused without one, and refuses an incomplete one", async () => {
    open(`/s/${SF}?fixture=1&tab=connection`);
    renderWithQuery(host(<System id={SF} />));
    const sec = await region();
    await vi.waitFor(() => expect(sec.textContent).toMatch(/Every live write to SuccessFactors is refused until/));
    fireEvent.click(within(sec).getByRole("button", { name: "Set write credential" }));
    const form = await within(sec).findByRole("form", { name: "Write credential of SuccessFactors" });
    fireEvent.click(within(form).getByRole("button", { name: "Save write credential" }));
    expect(await within(sec).findByRole("alert")).toBeTruthy();
  });

  it("sets it without showing a secret back, then removes it", async () => {
    open(`/s/${SF}?fixture=1&tab=connection`);
    renderWithQuery(host(<System id={SF} />));
    const sec = await region();
    fireEvent.click(await within(sec).findByRole("button", { name: "Set write credential" }));
    const form = await within(sec).findByRole("form", { name: "Write credential of SuccessFactors" });
    const user = within(form).queryByRole("textbox", { name: /Write user/ });
    if (user) fireEvent.change(user, { target: { value: "MERIDIAN_SF_WRITE" } });
    for (const el of form.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("input[type=password], textarea")) fireEvent.change(el, { target: { value: "secret-value" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save write credential" }));
    expect(await screen.findByText("SuccessFactors has a write credential now.")).toBeTruthy();
    await vi.waitFor(() => expect(within(sec).getByText("Set", { selector: ".mx-badge *, .mx-badge" })).toBeTruthy());
    expect(sec.textContent).not.toMatch(/secret-value/);
    fireEvent.click(within(sec).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("The write credential of SuccessFactors was removed. Live writes to it are refused.")).toBeTruthy();
    await vi.waitFor(() => expect(within(sec).getByText("Not set", { selector: ".mx-badge *, .mx-badge" })).toBeTruthy());
  });

  it("gives a viewer the state but no button", async () => {
    open(`/s/${ECC}?fixture=1&tab=connection&role=viewer`);
    renderWithQuery(host(<System id={ECC} />));
    const sec = await region();
    await vi.waitFor(() => expect(sec.textContent).toMatch(/Only a person who manages systems can set or remove it\./));
    expect(within(sec).queryByRole("button", { name: "Change or rotate" })).toBeNull();
  });
});

describe("the gate's missing write credential refusal", () => {
  it("is recognised by its sentence and links to the system's write credential", async () => {
    expect(productionRefusal(`Target system: ${GATE_NO_WRITE_CREDENTIAL}`)).toBe("write_credential_missing");
    expect(productionRefusal(GATE_NO_STAGING_WRITE)).toBe("write_credential_missing");
    open("/work?fixture=1");
    renderWithQuery(host(<ProductionRefusal text={GATE_NO_WRITE_CREDENTIAL} systemId={ECC} />));
    const link = await screen.findByRole("link", { name: "Set the write credential on Systems" });
    expect(link.getAttribute("href")).toContain(`/s/${ECC}?tab=connection`);
  });
});
