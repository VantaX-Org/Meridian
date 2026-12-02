import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { PageHeader } from "./PageHeader";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const css = readFileSync(join(__dirname, "kit.css"), "utf8");

describe("one way back", () => {
  it("a page with a trail shows no Back to link", () => {
    const { container } = render(<PageHeader title="Wave 3" crumbs={[{ label: "Home", href: "/" }, { label: "Waves", href: "/load/waves" }, { label: "Wave 3" }]} back={{ href: "/load/waves", label: "Back to waves" }} />);
    expect(container.querySelector(".mx-back")).toBeNull();
    expect(screen.getByTestId("page-crumbs")).toBeTruthy();
  });

  it("a page with no trail keeps its back link", () => {
    const { container } = render(<PageHeader title="Wave 3" back={{ href: "/load/waves", label: "Back to waves" }} />);
    expect(container.querySelector(".mx-back")).toBeTruthy();
  });

  it("the shell bar hides its trail and the top bar hides the locale, the page trail shows at every width", () => {
    expect(css).toContain(".mx-root .mx-subbar > .mx-crumbs { display: none; }");
    expect(css).toContain(".mx-root .mx-topbar .mx-locale { display: none; }");
    expect(css).toMatch(/\.mx-root \.mx-page-crumbs \{ display: block;/);
    expect(css).not.toContain(".mx-narrow-only { display: none; }");
  });

  it("the header sits on the 4px grid with at most 16px to the content", () => {
    expect(css).toContain(".mx-root .mx-head { display: grid; gap: var(--mx-s2); margin-block-end: var(--mx-s4); }");
    expect(css).toContain(".mx-root .mx-col > .mx-head { margin-block-end: 0; }");
  });
});
