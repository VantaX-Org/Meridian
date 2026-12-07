import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Scoring } from "./access/Scoring";
import { Audit } from "./ops/Audit";
import { Schedules } from "./ops/Schedules";
import { AccessCard } from "../people/AccessCard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());

const wrap = (n: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{n}</ToastHost></AletheiaProvider>);

describe("design D admin additions", () => {
  it("Scoring shows the threshold ruler, the per-country gap and the cost features", async () => {
    wrap(<Scoring />);
    expect(await screen.findByText("Where the thresholds sit")).toBeTruthy();
    expect(await screen.findByText("Per-country gates cannot be set yet")).toBeTruthy();
    expect(await screen.findByText("Cost model features")).toBeTruthy();
  });

  it("Audit verifies the chain", async () => {
    wrap(<Audit />);
    expect(await screen.findByText("Tamper check")).toBeTruthy();
    expect(await screen.findByText("Chain intact")).toBeTruthy();
  });

  it("Schedules shows the automation chain card", async () => {
    wrap(<Schedules />);
    expect(await screen.findByText("Automation chain")).toBeTruthy();
  });

  it("People access card shows licence and the roles gap for a user manager", async () => {
    wrap(<AccessCard />);
    expect(await screen.findByText("Access and licence")).toBeTruthy();
    expect(await screen.findByText(/Roles cannot be exported or imported yet/)).toBeTruthy();
  });
});
