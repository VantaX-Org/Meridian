import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  startMfaEnrolment: vi.fn(),
  confirmMfaEnrolment: vi.fn(),
  getMfaStatus: vi.fn(),
  stepUp: vi.fn(),
}));
vi.mock("@/lib/api/mfa", async (orig) => ({ ...(await orig<typeof import("@/lib/api/mfa")>()), ...api }));

import apiClient from "@/lib/api/client";
import type { MfaStatus } from "@/lib/api/mfa";
import { MfaEnrol } from "./MfaEnrol";
import { QrCode } from "./QrCode";
import { StepUpBody, StepUpHost } from "./StepUpHost";

const status = (over: Partial<MfaStatus> = {}): MfaStatus => ({
  enrolled: true, enabled_at: "2027-01-01T00:00:00Z", required: true, available: true, recovery_codes_left: 10,
  step_up_until: 0, step_up_with: "code", policy: { idle_minutes: 30, absolute_hours: 12, mfa_required: false }, ...over,
});
const unprocessable = (detail: string) => ({ isAxiosError: true, response: { status: 422, data: { detail } } });

beforeEach(() => Object.values(api).forEach((f) => f.mockReset()));

describe("QrCode", () => {
  it("draws each dark module once, inside a four-module quiet zone, and names itself", () => {
    const { container } = render(<QrCode rows={["101", "010", "101"]} label="QR for sam" />);
    const svg = container.querySelector("svg")!;
    expect(svg.getAttribute("viewBox")).toBe("0 0 11 11");
    expect(svg.getAttribute("role")).toBe("img");
    expect(svg.getAttribute("aria-label")).toBe("QR for sam");
    expect(container.querySelector(".mx-qr-fg")!.getAttribute("d")!.match(/M/g)).toHaveLength(5);
    expect(container.querySelector(".mx-qr-fg")!.getAttribute("d")).toContain("M4 4h1v1h-1z");
  });
});

describe("MfaEnrol", () => {
  it("goes password, scan, codes; shows the key once, keeps Done until the codes are kept", async () => {
    api.startMfaEnrolment.mockRejectedValueOnce(unprocessable("Your password is not right."));
    api.startMfaEnrolment.mockResolvedValueOnce({ secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/x", qr: ["1"], account: "sam@x.io" });
    api.confirmMfaEnrolment.mockRejectedValueOnce(unprocessable("That code is not right. Type the code your authenticator app shows now."));
    api.confirmMfaEnrolment.mockResolvedValueOnce({ recovery_codes: ["aaaaa-11111", "bbbbb-22222"], enabled_at: "2027-01-02T00:00:00Z" });
    const done = vi.fn();
    render(<MfaEnrol onDone={done} />);
    expect(screen.getByText("1. Confirm your password").getAttribute("aria-current")).toBe("step");

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Enter your password")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Your password is not right.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "right" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByText("JBSW Y3DP EHPK 3PXP")).toBeTruthy();
    expect(screen.getByRole("img", { name: "QR code to add Meridian for sam@x.io to your authenticator app" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Lost your device? Use a recovery code" })).toBeNull();
    const code = screen.getByLabelText("Code from your authenticator app");
    fireEvent.change(code, { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on two-step sign-in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("That code is not right.");
    fireEvent.change(code, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on two-step sign-in" }));

    expect(await screen.findByText("aaaaa-11111")).toBeTruthy();
    expect(screen.queryByText("JBSW Y3DP EHPK 3PXP")).toBeNull(); // the key is gone once set up
    const finish = screen.getByRole("button", { name: "Done" }) as HTMLButtonElement;
    expect(finish.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("I have kept my recovery codes"));
    expect(finish.disabled).toBe(false);
    fireEvent.click(finish);
    expect(done).toHaveBeenCalledTimes(1);
    expect(api.confirmMfaEnrolment).toHaveBeenLastCalledWith("123456");
  });
});

describe("StepUpBody", () => {
  const noop = () => undefined;
  it("shows loading and error with Try again", () => {
    const retry = vi.fn();
    const { rerender } = render(<StepUpBody load={{ state: "loading" }} onRetry={retry} onDone={noop} onCancel={noop} />);
    expect(screen.getByRole("status", { name: "Loading how you confirm" })).toBeTruthy();
    rerender(<StepUpBody load={{ state: "error", message: "Could not reach the server." }} onRetry={retry} onDone={noop} onCancel={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalled();
  });

  it("confirms with a code, with the password when two-step sign-in is off, and sends single sign-on to the identity provider", async () => {
    const done = vi.fn();
    api.stepUp.mockResolvedValue({ step_up_until: 1 });
    const { rerender } = render(<StepUpBody load={{ state: "ready", status: status() }} onRetry={noop} onDone={done} onCancel={noop} />);
    fireEvent.change(screen.getByLabelText("Code from your authenticator app"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(done).toHaveBeenCalledTimes(1));
    expect(api.stepUp).toHaveBeenLastCalledWith({ code: "123456" });

    rerender(<StepUpBody load={{ state: "ready", status: status({ enrolled: false, step_up_with: "password" }) }} onRetry={noop} onDone={done} onCancel={noop} />);
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(done).toHaveBeenCalledTimes(2));
    expect(api.stepUp).toHaveBeenLastCalledWith({ password: "pw" });

    rerender(<StepUpBody load={{ state: "ready", status: status({ available: false, step_up_with: "sso" }) }} onRetry={noop} onDone={done} onCancel={noop} />);
    const link = screen.getByRole("link", { name: "Confirm with your organisation's sign-in" });
    expect(link.getAttribute("href")).toMatch(/^\/api\/v1\/auth\/oidc\/start\?reauth=1&next=/);
  });
});

describe("StepUpHost", () => {
  type Handlers = { handlers: ({ rejected?: (e: unknown) => Promise<unknown> } | null)[] };
  const stepUpError = { config: { method: "post", url: "/api/v1/writeback/approve/1" }, response: { status: 401, headers: { "x-meridian-step-up": "required" }, data: {} } };
  const intercept = () => {
    const h = (apiClient.interceptors.response as unknown as Handlers).handlers.find((x) => x?.rejected);
    return h!.rejected!(stepUpError);
  };

  it("opens the sheet when an approval asks for a step-up, and Cancel fails the action in place", async () => {
    api.getMfaStatus.mockResolvedValue(status());
    const request = vi.spyOn(apiClient, "request");
    render(<StepUpHost />);
    let settled: unknown;
    void act(() => { void intercept().catch((e: unknown) => { settled = e; }); });
    expect(await screen.findByLabelText("Code from your authenticator app")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Cancel" })[0]);
    await waitFor(() => expect(settled).toBe(stepUpError));
    expect(request).not.toHaveBeenCalled();
    request.mockRestore();
  });

  it("repeats the request once the person confirms", async () => {
    api.getMfaStatus.mockResolvedValue(status());
    api.stepUp.mockResolvedValue({ step_up_until: 1 });
    const request = vi.spyOn(apiClient, "request").mockResolvedValue({ data: { ok: true } });
    render(<StepUpHost />);
    let result: unknown;
    void act(() => { void intercept().then((r) => { result = r; }); });
    fireEvent.change(await screen.findByLabelText("Code from your authenticator app"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(result).toEqual({ data: { ok: true } }));
    expect(request).toHaveBeenCalledWith(expect.objectContaining({ url: "/api/v1/writeback/approve/1", steppedUp: true }));
    request.mockRestore();
  });
});
