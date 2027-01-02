// After sign-in the user goes to the landscape, which shapes its next step once /me/permissions is loaded.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ push: vi.fn(), search: "" }));
const auth = vi.hoisted(() => ({ login: vi.fn(), verifyMfa: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/sign-in",
  useSearchParams: () => new URLSearchParams(nav.search),
}));
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ login: auth.login, verifyMfa: auth.verifyMfa, user: null, logout: vi.fn() }) }));

import SignInPage from "../page";

async function signIn() {
  render(<SignInPage />);
  fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "sam@x.io" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await waitFor(() => expect(nav.push).toHaveBeenCalledTimes(1));
  return nav.push.mock.calls[0]?.[0];
}

describe("sign-in redirect", () => {
  beforeEach(() => {
    nav.push.mockReset();
    auth.login.mockReset();
    auth.verifyMfa.mockReset();
    window.history.replaceState(null, "", "/sign-in");
  });

  it("sends a steward to the landscape, where their grants shape the next step", async () => {
    auth.login.mockResolvedValue({ id: "u1", email: "sam@x.io", name: "Sam", role: "data_steward", permissions: [] });
    expect(await signIn()).toBe("/");
  });

  it("keeps a safe ?next= target", async () => {
    window.history.replaceState(null, "", "/sign-in?next=/work");
    auth.login.mockResolvedValue({ id: "u1", email: "sam@x.io", name: "Sam", role: "admin", permissions: [] });
    expect(await signIn()).toBe("/work");
  });

  it("ignores an off-site ?next=", async () => {
    window.history.replaceState(null, "", "/sign-in?next=//evil.example");
    auth.login.mockResolvedValue({ id: "u1", email: "sam@x.io", name: "Sam", role: "admin", permissions: [] });
    expect(await signIn()).toBe("/");
  });

  it("asks for the authenticator code after a right password, then goes on to ?next=", async () => {
    window.history.replaceState(null, "", "/sign-in?next=/work");
    auth.login.mockResolvedValue({ challenge: "c1" });
    auth.verifyMfa.mockRejectedValueOnce({ response: { status: 401, headers: {}, data: { detail: "wrong" } } });
    auth.verifyMfa.mockResolvedValueOnce({ id: "u1", email: "sam@x.io", name: "Sam", role: "admin", permissions: [] });
    render(<SignInPage />);
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "sam@x.io" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    const code = await screen.findByLabelText("Code from your authenticator app");
    expect(code.getAttribute("autocomplete")).toBe("one-time-code");
    fireEvent.change(code, { target: { value: "12345" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Type the six digits your app shows.");
    fireEvent.change(code, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe("That code is wrong or already used. Try the next one.");
    fireEvent.change(code, { target: { value: "654321" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/work"));
    expect(auth.verifyMfa).toHaveBeenLastCalledWith("c1", "654321");
  });

  it("takes a recovery code, and goes back to the password when the challenge ran out", async () => {
    auth.login.mockResolvedValue({ challenge: "c1" });
    auth.verifyMfa.mockRejectedValue({ response: { status: 401, headers: { "x-meridian-mfa": "challenge_expired" }, data: {} } });
    render(<SignInPage />);
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "sam@x.io" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    fireEvent.click(await screen.findByRole("button", { name: "Lost your device? Use a recovery code" }));
    fireEvent.change(screen.getByLabelText("Recovery code"), { target: { value: "ab12c-de34f" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(auth.verifyMfa).toHaveBeenCalledWith("c1", "ab12c-de34f"));
    expect(await screen.findByText("That took too long. Sign in again.")).toBeTruthy();
    expect(screen.getByLabelText("Work email")).toBeTruthy();
  });
});
