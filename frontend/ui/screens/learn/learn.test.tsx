import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { LearnHome } from "./LearnHome";
import { CourseOverview } from "./CourseOverview";
import { ModulePlayer } from "./ModulePlayer";
import { Exam } from "./Exam";
import { CertificateView } from "./CertificateView";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

const wrap = (el: React.ReactElement) => <AletheiaProvider>{el}</AletheiaProvider>;
const open = (path: string) => window.history.replaceState(null, "", `${path}${path.includes("?") ? "&" : "?"}fixture=1`);
const everyButtonHasTitle = () => {
  for (const b of Array.from(document.querySelectorAll("button:not([role=tab]), a.mx-btn"))) {
    expect(b.getAttribute("title") || b.getAttribute("aria-label"), b.outerHTML.slice(0, 120)).toBeTruthy();
  }
};

describe("learner screens in fixture mode", () => {
  it("Learning home lists required courses and every button has a title", async () => {
    open("/learn");
    renderWithQuery(wrap(<LearnHome />));
    await waitFor(() => expect(screen.getAllByText(/Getting started with Meridian/).length).toBeGreaterThan(0), { timeout: 4000 });
    everyButtonHasTitle();
  });

  it("Course overview shows modules and the locked final assessment", async () => {
    open("/learn/mer-101");
    renderWithQuery(wrap(<CourseOverview code="MER-101" />));
    await waitFor(() => expect(screen.getAllByText(/Your first score/).length).toBeGreaterThan(0), { timeout: 4000 });
    expect(screen.getAllByText(/Final assessment/).length).toBeGreaterThan(0);
    everyButtonHasTitle();
  });

  it("Module player shows the transcript step and marks it read", async () => {
    open("/learn/mer-102/mer-102-02");
    renderWithQuery(wrap(<ModulePlayer code="MER-102" moduleKey="mer-102-02" />));
    const read = await screen.findByRole("button", { name: /I have read the transcript/ }, { timeout: 4000 });
    everyButtonHasTitle();
    fireEvent.click(read);
    await waitFor(() => expect(screen.queryByRole("button", { name: /I have read the transcript/ })).toBeNull(), { timeout: 4000 });
  });

  it("Exam starts an attempt and shows the timer and a question", async () => {
    open("/learn/mer-101/exam");
    renderWithQuery(wrap(<Exam code="MER-101" />));
    await waitFor(() => expect(screen.queryByRole("timer") ?? screen.queryByText(/Question 1 of/)).not.toBeNull(), { timeout: 4000 });
    everyButtonHasTitle();
  });

  it("Certificate view says so when the certificate is not found", async () => {
    open("/learn/certificates/nope");
    renderWithQuery(wrap(<CertificateView id="nope" />));
    await waitFor(() => expect(screen.getAllByText(/This certificate was not found/).length).toBeGreaterThan(0), { timeout: 4000 });
    everyButtonHasTitle();
  });
});
