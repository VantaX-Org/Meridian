import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetMfaFixture } from "@/lib/api/v2/fixtures/mfa";
import { SessionsCard, TwoStepCard } from "./Security";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const go = (qs = "") => window.history.replaceState(null, "", `/me?fixture=1${qs}`);
beforeEach(() => { resetMfaFixture(); go(); });
const mount = (node: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{node}</ToastHost></AletheiaProvider>);

describe("Two-step sign-in on Me", () => {
  it("is off, sets up through the sheet, then shows the facts and the recovery code actions", async () => {
    mount(<TwoStepCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Set up two-step sign-in" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.change(within(sheet).getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    fireEvent.change(await within(sheet).findByLabelText("Code from your authenticator app"), { target: { value: "123456" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Turn on two-step sign-in" }));
    fireEvent.click(await within(sheet).findByLabelText("I have kept my recovery codes"));
    fireEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    expect(await screen.findByText("Recovery codes left")).toBeTruthy();
    expect(screen.getByRole("button", { name: "New recovery codes" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Turn off" })).toBeTruthy();
  });
});

describe("Sessions on Admin, Sign in", () => {
  it("shows the tenant's rules and saves a shorter idle time and MFA for everyone", async () => {
    mount(<SessionsCard />);
    const idle = await screen.findByLabelText(/^Sign out after no activity/);
    expect((idle as HTMLSelectElement).value).toBe("30");
    expect([...(idle as HTMLSelectElement).options].map((o) => o.value)).toEqual(["5", "10", "15", "20", "30"]);
    fireEvent.change(idle, { target: { value: "15" } });
    fireEvent.click(screen.getByRole("switch", { name: "Everyone with a password needs two-step sign-in" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Session rules saved. They apply at each person's next request.")).toBeTruthy();
    const { getSessionPolicy } = await import("@/lib/api/mfa");
    await waitFor(async () => expect(await getSessionPolicy()).toEqual({ idle_minutes: 15, absolute_hours: 12, mfa_required: true }));
  });

  it("is read-only for a role without manage_users", async () => {
    go("&role=auditor");
    mount(<SessionsCard />);
    expect(((await screen.findByLabelText(/^Sign out after no activity/)) as HTMLSelectElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });
});
