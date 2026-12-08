import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { CertificateVerify } from "./CertificateVerify";
import { LearnCertificates } from "./LearnCertificates";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/learn?fixture=1"); });
afterEach(() => undo());
const wrap = (el: React.ReactElement) => <AletheiaProvider>{el}</AletheiaProvider>;

describe("certificate verification and list in fixture mode", () => {
  it("verify page shows a valid certificate", async () => {
    renderWithQuery(wrap(<CertificateVerify serial="MER-2026-000101" />));
    await waitFor(() => expect(screen.getAllByText(/genuine and current/).length).toBeGreaterThan(0), { timeout: 4000 });
    expect(screen.getAllByText("MER-2026-000101").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Demo Learner").length).toBeGreaterThan(0);
  });

  it("verify page says so when the serial is unknown", async () => {
    renderWithQuery(wrap(<CertificateVerify serial="NOPE-1" />));
    await waitFor(() => expect(screen.getAllByText(/No certificate has this serial/).length).toBeGreaterThan(0), { timeout: 4000 });
  });

  it("list shows certificates and downloads a PDF", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    renderWithQuery(wrap(<LearnCertificates />));
    await waitFor(() => expect(screen.getAllByText("MER-2026-000101").length).toBeGreaterThan(0), { timeout: 4000 });
    screen.getAllByTitle(/Download this certificate as a PDF/)[0]!.click();
    await waitFor(() => expect(open).toHaveBeenCalled());
    open.mockRestore();
  });
});
